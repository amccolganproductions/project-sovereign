"""
Errands (travel epic M5) — the page as the household's living instrument.

Every noble keeps a bound page/handmaid (household_generator.ensure_page).
This engine gives them work: v1 vocabulary is fetch_person ("bring X to me")
and deliver_word ("carry these words to X"), plus the muster reminder that
replaced the M2 toast — the page WALKS to you and says it.

An errand is a live, server-driven state machine built entirely from the
idle engine's primitives: the page HUNTS the target (seek machinery, belief
and doors and all), the summoned soul gets an ABSOLUTE-PRIORITY idle
decision (accept/refuse, in character — never a dice roll), an accepting
soul FOLLOWS the page back (M4's tail, on_lost="end"), and the page reports
what came of it. Refusals write memories and a regard shade on the
principal, whose next idle turn can react — the emergent chain the epic
wants.

State is live-only, like searches and tails: a restart drops a mid-stride
errand and the world self-heals (the page simply never reports; the errand
records lapse). Catch-up owes nothing.
"""
import threading

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

ERRAND_DEADLINE_MIN = 480   # an errand nobody completes lapses by evening
SUMMON_TIMEOUT_MIN = 90     # an unanswered summons reads as refusal
DONE_KEEP_MIN = 240         # finished errands stay visible this long
HUNT_RETRIES = 2            # an interrupted hunt resumes, it doesn't fail
REPORT_RETRIES = 3          # a lord's report is owed — keep walking to him
ERRAND_MAX_ROOMS = 10       # a page on an errand is thorough: twice the
                            # idle-whim search budget (SEEK_MAX_ROOMS=5)

# THE PAGE IS FREE, THE SUMMONED ONE STILL COMING (R3 SHOULD): a fetch whose page
# has reached the lord while the target lags a step behind. The PAGE's feet are
# his own again (page_engaged / active_actor_cids pass him by); the TARGET stays
# the errand's (fetch_target_cids, principal_of_fetched, her follow on the lord,
# the late admission) until she comes in, the trail is lost, or the deadline.
AWAITING_TARGET = "awaiting_target"

_conn = None
_errands = {}               # errand_id -> rec (live-only)
_late_joins = []            # raw roster 'joined' events of late admissions (pop_late_joins)
_seq = {"n": 0}
_LOCK = threading.RLock()

router = APIRouter()


def configure(conn):
    global _conn
    _conn = conn


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _new_id():
    _seq["n"] += 1
    return f"err_{_seq['n']}"


def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
    return row[0] if row else None


def active_actor_cids():
    """Every soul currently running an errand (any live stage). THE ROOT
    of live play's dead-on-arrival follow: a page WAITING for a summons
    answer (stage 'summon') holds no search/follow note, so the castle
    pass, the valet shadow and the idle league all saw him as free and
    reclaimed his feet — by the time the answer came he was rooms away,
    and the tail armed cold and ended. An errand-engaged soul's feet
    belong to the errand; this set is consulted by all three."""
    with _LOCK:
        return {rec["actor"] for rec in _errands.values()
                if rec["stage"] not in ("done", AWAITING_TARGET)}


def fetch_target_cids():
    """Every soul a live FETCH is about to bring somewhere — the other end of
    active_actor_cids(). Their feet belong to the errand just as the page's do,
    and for the same reason: the page will carry them home on his own step.

    THE JANK THIS ANSWERS (live play): the page found the lady, she said "I
    shall attend him" and her own resolve armed a goto on the spot. The goto
    is instant and mechanical; her summons-ACCEPT rides the LLM actor lane and
    lands several pulses later, so she was already standing in the lord's solar
    before the tail that was meant to walk her there was armed at all. The lord
    saw her appear out of nowhere instead of arriving behind his page.

    A refusal releases her: she is going nowhere with him, so her own word may
    have her feet back.
    """
    with _LOCK:
        return {rec["target"] for rec in _errands.values()
                if rec["kind"] == "fetch" and rec["stage"] != "done"
                and rec.get("target") and rec.get("outcome") != "refused"}


def player_summons_pending(player_id):
    """Every soul the PLAYER'S own fetch errand is waiting on an answer from.

    The stage is the whole test, and it is exact: `_step_hunt` sets stage
    'summon' at the moment the summons is spoken, and nothing moves it off
    'summon' but `on_summons_decided`. So this one set covers both halves of
    the wait — the note sitting unclaimed in `idle_engine._notes`, and the
    decision already riding the single-flight slot with the note popped.

    The idle pump reads this to let a background NPC talk YIELD the slot: the
    lord's own errand outranks two servants' conversation.
    """
    with _LOCK:
        return {rec["target"] for rec in _errands.values()
                if rec["kind"] == "fetch" and rec["stage"] == "summon"
                and rec["principal"] == player_id and rec.get("target")}


def page_engaged(page_cid, ignore_parley=False):
    """Busy pages carry nothing new: mid-hunt, mid-tail, mid-parley,
    already on an errand — or holding a seeker at the lord's door.

    ignore_parley=True FOR THE SPOKEN LANE, AND ONLY THAT LANE. Standing in
    a parley means "someone is waiting on your answer", which is exactly
    why an errand must not be dropped on you from outside it. But when the
    order is given IN that conversation — the lord turns to his page and
    says "fetch me Godwin" — the parley he is standing in is the very thing
    ordering him out of it, and the plain busy check refused every one of
    those. It was the whole of "he said he would go, walked to the door and
    came straight back": the fetch never started, so nothing held his feet,
    and the next castle pass returned him to his lord's side.
    """
    from db import idle_engine as ie
    n = ie._notes.get(page_cid) or {}
    if n.get("search") or n.get("follow"):
        return True
    if not ignore_parley and page_cid in ie._parley_members():
        return True
    try:
        from db import door_engine
        if door_engine.page_busy(page_cid):
            return True
    except Exception:
        pass
    return any(r["actor"] == page_cid
               and r["stage"] not in ("done", AWAITING_TARGET)
               for r in _errands.values())


def active_errand_of(principal_cid):
    """The principal's live errand. One whose page is still on his feet beats
    one only waiting on its target (AWAITING_TARGET frees the page for a new
    fetch, and /api/errand/state should show the fetch he is running)."""
    waiting = None
    for r in _errands.values():
        if r["principal"] == principal_cid and r["stage"] != "done":
            if r["stage"] != AWAITING_TARGET:
                return r
            if waiting is None:
                waiting = r
    return waiting


def last_errand_of(principal_cid):
    live = active_errand_of(principal_cid)
    if live:
        return live
    done = [r for r in _errands.values() if r["principal"] == principal_cid]
    done.sort(key=lambda r: -r.get("done_min", 0))
    return done[0] if done else None


def fetched_companion_of(conn, page_cid, principal_cid, locations, target_cid=None):
    """If this page just brought home an accepted fetch summons for this
    principal, and the fetched soul is co-located in the same room, return
    their cid so the arrival parley can include them as a participant rather
    than scenery. Without this, active_parley_members was {player, page} and
    the fetched person stood mute in a corner while no report reached them.
    `target_cid`: only the soul this arrival brings (its beat's fetched_cid) -
    an older summons of the same page's is not this arrival's (round 3, C2)."""
    with _LOCK:
        p_room = locations.get(principal_cid)
        matching = [
            rec for rec in _errands.values()
            if rec.get("actor") == page_cid
            and rec.get("principal") == principal_cid
            and rec.get("kind") == "fetch"
            and rec.get("outcome") == "accepted"
            and (target_cid is None or rec.get("target") == target_cid)
        ]
        if not matching:
            return None
        matching.sort(key=lambda r: -(r.get("done_min") or r.get("created_min") or 0))
        for rec in matching:
            t_cid = rec.get("target")
            if t_cid and p_room and locations.get(t_cid) == p_room:
                return t_cid
    return None


# How a fetched soul reads in the lord's talk when she steps in after it opened (the SAME
# reason main's arrival path files for a companion already in the room).
FETCHED_ADMIT_WHY = "the lord sent for you, and you have just been brought before him"


def principal_of_fetched(cid):
    """The principal of the live fetch that is bringing `cid` in, or None. The
    escorted passage of a lagging fetched soul is judged against HIM (a page
    may fetch for an NPC lord into his own chamber), never a hardcoded player."""
    with _LOCK:
        for rec in _errands.values():
            if rec.get("kind") == "fetch" and rec.get("target") == cid \
                    and rec.get("stage") != "done":
                return rec.get("principal")
    return None


def _admit_late_fetched(rec, player_id):
    """THE LATE STEP-IN (bugs-1124 R3-P5): the page reached the lord a step ahead and the
    parley opened with {lord, page} alone; the fetched soul who steps in a moment later is
    ADMITTED to that talk through the one door (main._admit_to_parley), with the same
    'sent for by the lord' reason the arrival path gives. No talk open, or she is already
    in it, or the page is no longer in it (unless he was freed - AWAITING_TARGET - and
    the lord still talks with someone) -> nothing."""
    from db import idle_engine as ie
    if rec.get("principal") != player_id:
        return
    m = ie._main_live()
    if m is None:
        return
    try:
        members = getattr(m, "active_parley_members", None) or set()
        t = rec.get("target")
        # A FREED page (AWAITING_TARGET) may have left the talk before she came
        # in (afk-1129 rev1): his part was done, the lord's talk is what she
        # was brought to, so his absence from it no longer keeps her out - while
        # the lord still talks with SOMEONE (a talk emptied of all but him is
        # over on his screen; she is not drawn into it).
        _page_ok = rec.get("actor") in members or (
            rec.get("stage") == AWAITING_TARGET and bool(set(members) - {player_id, t}))
        if player_id in members and _page_ok and t not in members \
                and m.character_locations.get(t) == m.character_locations.get(player_id):
            m._admit_to_parley(t, why=FETCHED_ADMIT_WHY)
            # ONCE per summons (round 3, N2/C2): the done record lives on for
            # DONE_KEEP_MIN, and a later knock of the page's must not bring her again
            rec["parley_admitted"] = True
            # ...and SEEN to join (R3 SHOULD): a background pulse admits her, so
            # no chat turn carries her onto the cast rail. The pulse refreshes,
            # and her 'joined' event waits in pop_late_joins for it.
            with _LOCK:
                _late_joins.append({"kind": "joined", "cid": t, "how": "fetched"})
                del _late_joins[:-8]
            ie.mark_moved()
    except Exception as exc:
        print(f"[errand] late fetched admission skipped: {exc}")


def admit_fetched_with(page_cid, player_id, target_cid):
    """The page came home into the lord's LIVE talk by its door (a knock off the
    directed-line lane, main.post_parley_interject) with an accepted summons:
    the soul he brought steps in with him (review C2) - the late step-in's own
    door and 'joined' (_admit_late_fetched), as the arrival parley admits her.
    Only the soul THIS knock brings home (`target_cid`, carried on the directed
    line), and only once per summons (round 3, N2/C2): a later knock of the
    page's about other business never drags an earlier-fetched soul back in."""
    if not target_cid:
        return
    with _LOCK:
        recs = [r for r in _errands.values()
                if r.get("actor") == page_cid and r.get("principal") == player_id
                and r.get("kind") == "fetch" and r.get("outcome") == "accepted"
                and r.get("target") == target_cid and not r.get("parley_admitted")]
        recs.sort(key=lambda r: -(r.get("done_min") or r.get("created_min") or 0))
    if recs:
        _admit_late_fetched(recs[0], player_id)


def pop_late_joins():
    """The 'joined' roster events of souls a background pulse admitted to the
    lord's talk since the last call (raw: main.mask_roster_events shapes them)."""
    with _LOCK:
        out = list(_late_joins)
        _late_joins.clear()
    return out


def public_state(rec):
    if not rec:
        return None
    return {"id": rec["id"], "kind": rec["kind"], "stage": rec["stage"],
            "outcome": rec.get("outcome"),
            "page_name": rec["actor_name"], "target_name": rec["target_name"]}


# ---------------------------------------------------------------------------
# Starting errands
# ---------------------------------------------------------------------------

def _mint(conn, fort_id, kind, page_cid, page_name, principal_cid,
          principal_name, target_cid, target_name, line, now_min):
    roles_row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                     {"id": page_cid})
    actor_role = " ".join(roles_row[0] or []) if roles_row else ""
    from db import idle_engine as ie
    rec = {"id": _new_id(), "kind": kind, "fort": fort_id,
           "actor": page_cid, "actor_name": page_name,
           "actor_role": actor_role,
           "principal": principal_cid, "principal_name": principal_name,
           "target": target_cid, "target_name": target_name,
           "line": (line or "").strip()[:220] or None,
           "stage": "hunt", "outcome": None,
           "principal_room": None,
           "created_min": now_min, "created_tick": ie._pulse_tick["n"],
           "asked_min": None, "asked_tick": None,
           "done_min": None, "done_tick": None}
    _errands[rec["id"]] = rec
    return rec


def _newest_word_wins(conn, cid):
    """A fresh errand supersedes any standing order on its actor: a page
    still bound by yesterday's "attend in the Courtyard" would spend his
    idle turns obedience-brooding right through the new fetch (live play:
    "he's off brooding now"). The lord's newest word IS the order."""
    try:
        from db import order_engine as oe
        oe.clear(conn, cid)
    except Exception:
        pass


def _room_name(conn, room_id):
    if not room_id:
        return None
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
               {"id": room_id})
    return (row[0] or None) if row else None


def _instant_first_step(conn, fort_id, cid, locations, roster, player_id,
                        events, now_min):
    """The page leaves the moment the order is given, not on the next
    minute's pump ("he waits for a minute to tick over" — live play).
    Re-arm the fresh search's step gate and run one real advance; other
    active searchers at this exact minute just walk a touch faster once."""
    from db import idle_engine as ie
    s = (ie._notes.get(cid) or {}).get("search")
    if not s:
        return
    s["last_step_min"] = now_min - 1
    s["last_step_tick"] = ie._pulse_tick["n"] - 1
    try:
        ie._advance_searches(conn, fort_id, locations, roster, player_id,
                             events, now_min)
    except Exception as exc:
        print(f"[errand] instant first step skipped: {exc}")


def _summons_opening(conn, principal_name, locations, principal_cid):
    """The page's spoken summons, grounded in where the lord truly is —
    an ungrounded scene had him inventing 'In the Great Hall' (live play)
    while the lord waited in the lodgings."""
    where = _room_name(conn, locations.get(principal_cid))
    return (f"{principal_name} asks that you attend them, at once — "
            f"in the {where}." if where
            else f"{principal_name} asks that you attend them, at once.")


def start_fetch(conn, fort_id, page_cid, page_name, principal_cid,
                principal_name, target_cid, target_name, locations, roster,
                player_id, events, now_min, line=None):
    """'Bring X to me.' The page hunts the target; the rest unfolds on the
    pump. The line, if given, colours the summons the page will speak."""
    from db import idle_engine as ie
    rec = _mint(conn, fort_id, "fetch", page_cid, page_name, principal_cid,
                principal_name, target_cid, target_name, line, now_min)
    rec["principal_room"] = locations.get(principal_cid)
    _newest_word_wins(conn, page_cid)
    # who-moves audit 2026-10-12 (chip-audit leftover): a fetch that takes a
    # soul off the lord's arm said nothing. Read the arm BEFORE the hunt
    # supplants it; the caller files the "released" line (released_arm_deed).
    _arm_prev = ((ie._notes.get(page_cid) or {}).get("follow") or {})
    _arm_with = _arm_prev.get("t_cid") if _arm_prev.get("abreast") else None
    with ie._PUMP_LOCK:
        ie.consume_pending_approach(conn, page_cid)
        ie._begin_search(conn, fort_id, page_cid, page_name,
                         {"cid": target_cid, "name": target_name},
                         {"opening": _summons_opening(conn, principal_name,
                                                      locations,
                                                      principal_cid),
                          "max_rooms": ERRAND_MAX_ROOMS},
                         locations, roster, player_id, events, now_min)
        _s_now = (ie._notes.get(page_cid) or {}).get("search") or {}
        rec["released_arm"] = (_s_now.get("released_arm")
                               or (_arm_with if not (ie._notes.get(page_cid)
                                                     or {}).get("follow")
                                   else None))
        _instant_first_step(conn, fort_id, page_cid, locations, roster,
                            player_id, events, now_min)
    return rec


def released_arm_deed(conn, rec):
    """The turn deed for a fetch that took the page off an arm: the existing
    contact_engine "released" arm line, or None when no arm was let go.
    Never raises. No new text."""
    try:
        other = (rec or {}).get("released_arm")
        if not other:
            return None
        from db import contact_engine as ce
        from db import handshake as hs
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                   {"id": other})
        other_nm = (row[0] if row and row[0] else None) or "someone"
        return hs.deed(rec.get("actor"), ce.deed_line(
            "arm", rec.get("actor_name"), other_nm, "released"), "done")
    except Exception as exc:
        print(f"[errand] released-arm deed skipped: {exc}")
        return None


def start_word(conn, fort_id, page_cid, page_name, principal_cid,
               principal_name, target_cid, target_name, line, locations,
               roster, player_id, events, now_min):
    """'Carry these words to X.' A message-run: hunt, speak, return."""
    from db import idle_engine as ie
    rec = _mint(conn, fort_id, "word", page_cid, page_name, principal_cid,
                principal_name, target_cid, target_name, line, now_min)
    rec["principal_room"] = locations.get(principal_cid)
    _newest_word_wins(conn, page_cid)
    with ie._PUMP_LOCK:
        ie.consume_pending_approach(conn, page_cid)
        ie._begin_search(conn, fort_id, page_cid, page_name,
                         {"cid": target_cid, "name": target_name},
                         {"opening": None, "max_rooms": ERRAND_MAX_ROOMS},
                         locations, roster, player_id, events, now_min)
        _instant_first_step(conn, fort_id, page_cid, locations, roster,
                            player_id, events, now_min)
    return rec


_DRINK_WANTS = {
    "wine": ("wine_bottle", "wine_cask"), "wine_bottle": ("wine_bottle", "wine_cask"),
    "spiced_wine": ("spiced_wine", "wine_cask"), "spiced": ("spiced_wine", "wine_cask"),
    "cordial": ("strong_cordial", "wine_cask"), "strong_cordial": ("strong_cordial", "wine_cask"),
    "mead": ("honey_mead", "ale_cask"), "honey_mead": ("honey_mead", "ale_cask"),
    "ale": ("ale_jug", "ale_cask"), "beer": ("ale_jug", "ale_cask"), "jug": ("ale_jug", "ale_cask"),
}


def start_fetch_drink(conn, fort_id, servant_cid, principal_cid, want="ale",
                      locations=None, events=None, now_min=0):
    """Send a servant to draw an ale jug or wine bottle from the keep cellar into principal's room.
    Returns an honest dry-cellar refusal when the fort's barn/cellar holds none."""
    from db import econ, keep_table as kt, room_items
    if locations is None:
        try:
            import tick_engine
            locations = tick_engine._get_locations() or {}
        except Exception:
            locations = {}
    if not now_min:
        now_min = kt._now_min(conn)
    proom = (locations or {}).get(principal_cid)
    if not proom and principal_cid:
        r0 = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(principal_cid)})
        proom = r0[0] if r0 else None
    if not fort_id and proom:
        fort_id = kt._fort_of_room(conn, proom)
    if not servant_cid and principal_cid:
        try:
            from db.household_generator import page_of
            servant_cid = page_of(conn, principal_cid)
        except Exception:
            servant_cid = None
    if not fort_id:
        return {"ok": False, "reason": "no_fort", "message": "There is no keep cellar here to draw from."}
    if not servant_cid:
        return {"ok": False, "reason": "no_servant", "message": "There is no servant at hand to send."}
    if not proom:
        return {"ok": False, "reason": "no_room", "message": "Nowhere to set the drink down."}
    w = str(want or "ale").strip().lower()
    if w in ("", "any", "drink"):
        est0 = econ.load(conn)
        gk, cask = ("ale_jug", "ale_cask") if econ.barn_stock(est0, fort_id, "ale_cask") >= kt.STASH_CASK_DRAIN else ("wine_bottle", "wine_cask")
    else:
        gk, cask = _DRINK_WANTS.get(w, ("ale_jug", "ale_cask"))
    iid, item_label = None, "a jug of ale"
    if cask == "wine_cask":
        croom = kt.find_cellar_room(conn, fort_id)
        if croom and str(croom) != str(proom):
            c_btls = [it for it in room_items.items_in_room(conn, croom)
                      if it.get("visual_kind") in kt.BOTTLE_GOODS and int(it.get("cups_left", 1) or 0) > 0]
            pick = next((it for it in c_btls if it.get("good_key") == gk), c_btls[0] if c_btls and w in ("", "any", "drink", "wine") else None)
            if pick:
                _pl = (pick.get("label") or "bottle of wine").lower()
                iid, item_label = pick["id"], (_pl if _pl.startswith(("a ", "an ", "the ")) else f"a {_pl}")
                conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": iid})
                conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": str(principal_cid), "i": iid})
                room_items.place_item(conn, iid, str(proom), spot="table", by_cid=str(servant_cid), now_min=int(now_min))
        if not iid:
            res = kt.stock_solar_stash(conn, principal_cid, str(proom), good_key=gk, now_min=int(now_min))
            if not res.get("ok"):
                return {"ok": False, "reason": "dry_cellar", "message": res.get("reason") or "The wine cellar stands dry."}
            iid, item_label = res["item_id"], f"a {kt.tc.good_name(gk).lower()}"
    else:
        if gk == "honey_mead":
            res = kt.stock_solar_stash(conn, principal_cid, str(proom), good_key=gk, now_min=int(now_min))
            if not res.get("ok"):
                return {"ok": False, "reason": "dry_cellar", "message": res.get("reason") or "The ale casks stand dry."}
            iid, item_label = res["item_id"], "a bottle of mead"
        else:
            with econ.ECON_LOCK:
                est = econ.load(conn)
                if econ.barn_stock(est, fort_id, "ale_cask") < kt.STASH_CASK_DRAIN:
                    return {"ok": False, "reason": "dry_cellar", "message": "The ale casks stand dry; there is nothing in the cellar to fetch."}
                took = econ.barn_take(est, fort_id, "ale_cask", kt.STASH_CASK_DRAIN, conn=conn)
                if took <= 0.0:
                    return {"ok": False, "reason": "dry_cellar", "message": "The ale casks stand dry."}
                econ.save(conn, est)
            iid = kt.mint_bottle(conn, "ale_jug", owner_cid=str(principal_cid), room_id=str(proom), spot="table",
                                 now_min=int(now_min), name="Jug of ale")
    srow = _one(conn, "MATCH (c:Character {id: $i}) RETURN c.name", {"i": str(servant_cid)})
    sname = (srow[0] if srow and srow[0] else None) or "Your servant"
    msg = f"{sname} fetches {item_label} from the cellar and sets it on the table."
    if events is not None:
        events.append(f"({msg})")
    return {"ok": True, "item_id": iid, "good_key": gk, "fort_id": str(fort_id), "room_id": str(proom),
            "servant_cid": str(servant_cid), "principal_cid": str(principal_cid), "message": msg, "narration": msg}


# ---------------------------------------------------------------------------
# The pump steps (called from idle_engine.pump, same request thread)
# ---------------------------------------------------------------------------

def on_pump(conn, fort_id, locations, roster, player_id, events, now_min):
    if not _errands:
        return
    from db import idle_engine as ie
    with _LOCK:
        rmap = {m["cid"]: m for m in roster}
        for rec in list(_errands.values()):
            if rec["stage"] == "done":
                if ie._elapsed(rec, now_min, "done_min", "done_tick") > DONE_KEEP_MIN:
                    _errands.pop(rec["id"], None)
                continue
            _late = ie._elapsed(rec, now_min, "created_min", "created_tick") > ERRAND_DEADLINE_MIN
            if rec["fort"] != fort_id and not (_late and rec["stage"] == AWAITING_TARGET):
                continue  # another bubble's errand waits for its fort
            if _late:
                # (a freed page's errand lapses wherever the lord has gone: her
                # summons tail must not outlive it - Carbon r3)
                _lapse(conn, rec, now_min, player_id=player_id,
                       events=events)
                continue
            if rec["stage"] == "hunt":
                _step_hunt(conn, fort_id, rec, locations, roster, rmap,
                           player_id, events, now_min)
            elif rec["stage"] == "summon":
                _step_summon(conn, fort_id, rec, locations, roster, rmap,
                             player_id, events, now_min)
            elif rec["stage"] in ("lead", "return", AWAITING_TARGET):
                _step_report(conn, fort_id, rec, locations, roster, rmap,
                             player_id, events, now_min)


def _co_located(conn, locations, a, b):
    from db import idle_engine as ie
    ra, rb = locations.get(a), locations.get(b)
    return bool(ra) and ra == rb and not ie._unseeable(conn, a, b)


def _held_fast(conn, fort_id, cid):
    """Mid-parley or staged by a live drama beat: any hunt begun now would
    abort on its first step. Errand retries WAIT through this instead of
    burning themselves out against it."""
    from db import idle_engine as ie
    if cid in ie._parley_members():
        return True
    try:
        from db import drama_engine as de
        return cid in de.live_overrides(conn, fort_id)
    except Exception:
        return False


def _speak(events, locations, player_id, room, who, line, cid=None):
    """A spoken line reaches the player only when he is there to hear - as a
    speech bubble over the speaker's head with a Join button (bug inbox 10-21
    eve: it was Chronicle text, the margin only). No cid to anchor a bubble on
    falls back to the old text line."""
    if events is not None and room and locations.get(player_id) == room and line:
        if cid:
            from db import npc_scene
            npc_scene.show_line("errand", cid, who, line)
        else:
            events.append(f"{who}: \"{line}\"")


def _report_why(rec, principal_is_player):
    """A LORD'S PAGE COMES BACK TO REPORT (review C12, 11-30): the written
    `opening` ("My lord - I could not find X.") is no longer spoken - the page's
    first word is his own turn of the talk - so what he comes back to say rides
    as his `why` (DYN_ENTRY_REASON), and the report is flagged so a sitting or a
    talk turned private does not turn the lord's own errand away
    (idle_engine._stage_arrival). A fetch that brings its soul is
    _resolve_fetch_arrival's. {} for any other return."""
    if not principal_is_player:
        return {}
    nm = rec.get("target_name") or "the one the lord sent for"
    out = rec.get("outcome")
    # PROMPT TEXT (orchestrator, 11-30): second person, as every why that
    # fills DYN_ENTRY_REASON "HOW YOU CAME INTO THIS TALK: {why}." is.
    if out == "not_found":
        why = f"you went to find {nm} at the lord's word, and could not find {nm}"
    elif out == "refused":
        why = f"you carried the lord's summons to {nm}, and {nm} will not come"
        if rec.get("refusal_line"):
            why += f"; {nm} said: \"{rec['refusal_line']}\""
    elif out == "delivered" and rec.get("kind") == "word":
        why = f"you carried the lord's word to {nm}, and it is delivered"
    else:
        return {"flags": {"errand_report": True}}
    return {"why": why, "flags": {"errand_report": True}}


def _start_return(conn, fort_id, rec, locations, roster, player_id, events,
                  now_min, stage, opening=None):
    from db import idle_engine as ie
    principal_is_player = rec["principal"] == player_id
    target = ({"is_player": True, "name": "the lord"} if principal_is_player
              else {"cid": rec["principal"], "name": rec["principal_name"]})
    # The page KNOWS where he left his master — the walk home tries there
    # FIRST, not a cold ask-everyone hunt ("he should first try where he
    # left me, surely??" — live play, six asks in one minute, Jorunn
    # among them while she walked at his heels). Seeded at the errand's
    # CREATED minute: if the errand ran long, the memory is honestly
    # stale and the belief hunt takes over.
    # A lord who has NOT MOVED since is where she left him, and the sighting
    # is fresh: she walks straight back and asks no bystander (a lie or an
    # old lead from a passer-by used to send her through eight rooms).
    unmoved = bool(rec.get("principal_room")
                   and locations.get(rec["principal"]) == rec["principal_room"])
    if rec.get("principal_room"):
        try:
            ie._note_sighting(rec["actor"], rec["principal"],
                              rec["principal_room"],
                              now_min if unmoved else rec["created_min"])
        except Exception:
            pass
    rec["stage"] = stage
    decision = {
        "opening": opening,
        "max_rooms": ERRAND_MAX_ROOMS,
        **_report_why(rec, principal_is_player),
    }
    if unmoved:
        decision["direct_room"] = rec["principal_room"]
    # When bringing home an accepted summons, pass the target to the search
    # lane so the page carries their follower across thresholds with them
    # instead of pacing ahead on two independent clocks that drop the tail.
    if stage == "lead" and rec.get("target"):
        decision["trailer_cid"] = rec["target"]
        decision["trailer_name"] = rec.get("target_name")
        # Survives the tow pointer: the arrival resolver (idle_engine
        # _resolve_fetch_arrival) decides the line from who is truly here.
        decision["fetched_cid"] = rec["target"]
        decision["fetched_name"] = rec.get("target_name")
    ie._begin_search(conn, fort_id, rec["actor"], rec["actor_name"], target,
                     decision,
                     locations, roster, player_id, events, now_min)


def _step_hunt(conn, fort_id, rec, locations, roster, rmap, player_id,
               events, now_min):
    from db import idle_engine as ie
    if (ie._notes.get(rec["actor"]) or {}).get("search"):
        return  # still hunting
    page, target = rec["actor"], rec["target"]
    if not _co_located(conn, locations, page, target):
        # Interrupted is not failed: a page stopped along the way (pulled
        # into a parley, staged by a scene — the abort stamp says so)
        # takes the hunt up again once free, instead of reporting a
        # search he never ran ("gave up very quickly", live play).
        n_pg = ie._notes.get(page) or {}
        if n_pg.get("search_aborted_min") is not None \
                and rec.get("hunt_retries", 0) < HUNT_RETRIES \
                and ie._elapsed(rec, now_min, "created_min", "created_tick") <= ERRAND_DEADLINE_MIN:
            if _held_fast(conn, fort_id, page):
                return  # waiting burns no retry; the deadline bounds it
            n_pg.pop("search_aborted_min", None)
            rec["hunt_retries"] = rec.get("hunt_retries", 0) + 1
            ie._begin_search(conn, fort_id, page, rec["actor_name"],
                             {"cid": target, "name": rec["target_name"]},
                             {"opening": None,
                              "max_rooms": ERRAND_MAX_ROOMS},
                             locations, roster, player_id, events, now_min)
            return
        # The hunt ended without the quarry: report the failure home.
        if (rec.get("order") or rec.get("matter")) and rec.get("outcome") is None:
            _order_failed(conn, rec, "The page could not find the officer to give him the order." if rec.get("order")
                          else "The page could not find them to deliver your answer.")
        rec["outcome"] = rec["outcome"] or "not_found"
        _start_return(
            conn, fort_id, rec, locations, roster, player_id, events, now_min,
            stage="return",
            opening=(f"My lord — I could not find {rec['target_name']}."
                     if rec["principal"] == player_id else None))
        return
    room = locations.get(page)
    if rec["kind"] == "word" and (rec.get("order") or rec.get("matter")):
        # crime-flow C2.5: a SEALED ORDER or council_rec answer, handed over, acts now
        is_ord = bool(rec.get("order"))
        if events is not None and room and locations.get(player_id) == room:
            events.append(f"({rec['actor_name']} hands {rec['target_name']} "
                          f"{'your sealed order' if is_ord else 'your sealed answer'}.)")
        try:
            from db import matter_post
            (matter_post.page_order_arrived if is_ord else matter_post.page_matter_arrived)(conn, rec, now_min)
        except Exception as exc:
            print(f"[errand] page delivery not acted: {exc}")
        rec["outcome"] = "delivered"
        _start_return(conn, fort_id, rec, locations, roster, player_id,
                      events, now_min, stage="return")
        return
    if rec["kind"] == "word":
        # Speak the word, leave the memory, and turn for home.
        line = rec["line"] or "My master sends greetings."
        _speak(events, locations, player_id, room, rec["actor_name"],
               f"Word from {rec['principal_name']}: \"{line}\"",
               cid=rec["actor"])
        try:
            ie._write_event_memory(
                conn, target,
                f"{rec['principal_name']}'s {_page_word(rec)} "
                f"{rec['actor_name']} brought {rec['target_name']} word: "
                f"\"{line}\"", now_min)
        except Exception:
            pass
        rec["outcome"] = "delivered"
        _start_return(conn, fort_id, rec, locations, roster, player_id,
                      events, now_min, stage="return")
        return
    # fetch: the summons is delivered; the summoned soul now DECIDES —
    # an absolute-priority idle turn (idle_engine's summons lane), never
    # a dice roll. The line names the lord's CURRENT room (recomputed at
    # delivery — he may have moved since the page set out).
    line = rec["line"] or _summons_opening(conn, rec["principal_name"],
                                           locations, rec["principal"])
    _speak(events, locations, player_id, room, rec["actor_name"], line,
           cid=rec["actor"])
    ie._note(target)["summons"] = {
        "errand_id": rec["id"], "page_cid": page,
        "page_name": rec["actor_name"],
        "principal_cid": rec["principal"],
        "principal_name": rec["principal_name"], "line": line,
        "asked_min": now_min, "asked_tick": ie._pulse_tick["n"]}
    rec["stage"] = "summon"
    rec["asked_min"] = now_min
    rec["asked_tick"] = ie._pulse_tick["n"]


def _step_summon(conn, fort_id, rec, locations, roster, rmap, player_id,
                 events, now_min):
    from db import idle_engine as ie
    snote = (ie._notes.get(rec["target"]) or {}).get("summons")
    if snote and snote.get("errand_id") == rec["id"]:
        if ie._elapsed(rec, now_min, "asked_min", "asked_tick") > SUMMON_TIMEOUT_MIN:
            # Silence is an answer.
            ie._note(rec["target"]).pop("summons", None)
            on_summons_decided(conn, fort_id, rec["id"], rec["target"], False,
                               None, locations, player_id, events, now_min)
        return
    # The note is gone but no decision reached us (a restart, a death):
    # treat as silence after the timeout.
    if ie._elapsed(rec, now_min, "asked_min", "asked_tick") > SUMMON_TIMEOUT_MIN \
            and rec["stage"] == "summon":
        on_summons_decided(conn, fort_id, rec["id"], rec["target"], False,
                           None, locations, player_id, events, now_min)


def on_summons_decided(conn, fort_id, errand_id, target_cid, accepted, line,
                       locations, player_id, events, now_min):
    """The summoned soul has spoken (idle_engine's summons lane executes
    here). Accept → they fall in behind the page (M4's tail) while the page
    turns for home. Refuse → the page carries the refusal back."""
    from db import idle_engine as ie
    rec = _errands.get(errand_id)
    if not rec or rec["stage"] != "summon":
        return
    roster = ie._roster_hint(conn, fort_id)
    room = locations.get(rec["actor"])
    if accepted:
        _speak(events, locations, player_id, locations.get(target_cid),
               rec["target_name"], line or "Very well — lead on.", cid=target_cid)
        try:
            # a DECISION of the summoned soul: kept as data (user 11-05)
            _led = {"summoned_by": rec['principal_name'],
                    "sent_by": f"their {_page_word(rec)}",
                    "answer": "went"}
            # WHERE the summons brings her (grounding, 2026-11-10). Without
            # it her newest decision said only "went", while the entry below
            # it still had her resolved to stay in the hall at dinner:
            # summoned to her lord's solar she told him "not here - come to
            # your solar" (26B, 13 of 30 replays; 2 of 30 with the room named
            # here and the Location line saying she is in it).
            try:
                _to = _room_name(conn, locations.get(rec["principal"]))
            except Exception:
                _to = ""
            if _to:
                _led["came_to"] = _to
            ie._ledger(conn, target_cid, "summons_answered", _led,
                       now_min=now_min)
        except Exception:
            pass
        rec["outcome"] = "accepted"
        # She is leaving the room, so the talk she was in cannot simply pick
        # up where it paused: the background scene YIELDED its slot for this
        # answer (idle_engine's pump gate), and an accepted summons takes one
        # of its two speakers away with the page. Close it here, BEFORE the
        # goto and the tail, so the scene does not resume around a soul who is
        # already walking out of it. A refusal closes nothing — she is going
        # nowhere, and the talk resumes untouched on the next pump.
        try:
            from db import npc_scene
            sc_live = npc_scene.live()
            if sc_live and target_cid in set(npc_scene.member_cids(sc_live)):
                # With three or more speaking, the summoned soul alone leaves
                # and the talk goes on; with two it closes, as it always did.
                if not npc_scene.leave(conn, target_cid,
                                       "called away by the lord's page"):
                    npc_scene.close("called away by the lord's page")
        except Exception as exc:
            print(f"[errand] scene close on summons skipped: {exc}")
        # Belt and braces: the follow tail gives the WALK its look, but a
        # tail that breaks (the page outpaces her, a door, a scene) used
        # to strand an accepted summons — she said "I will go at once"
        # and never went (live play). A standing goto-order means the
        # castle pass delivers her to the lord's room regardless; it
        # expires on its own if the moment passes.
        try:
            from db import order_engine as oe
            lord_room = locations.get(rec["principal"])
            if lord_room:
                oe.give_order(conn, target_cid, "goto", lord_room,
                              _room_name(conn, lord_room) or "",
                              45, now_min, by_cid=rec["principal"])
        except Exception as exc:
            print(f"[errand] summons goto-order skipped: {exc}")
        with ie._PUMP_LOCK:
            ie._begin_follow(conn, fort_id, target_cid,
                             rmapped_name(roster, target_cid,
                                          rec["target_name"]),
                             {"cid": rec["actor"],
                              "name": rec["actor_name"]},
                             locations, roster, player_id, events, now_min,
                             reason="summons", max_min=180, on_lost="goto")
        _start_return(
            conn, fort_id, rec, locations, roster, player_id, events, now_min,
            stage="lead", opening=None)   # the line is chosen AT ARRIVAL
    else:
        _speak(events, locations, player_id, locations.get(target_cid),
               rec["target_name"], line or "Tell your master I shall not come.",
               cid=target_cid)
        try:
            ie._ledger(conn, target_cid, "summons_answered",
                       {"summoned_by": rec['principal_name'],
                        "sent_by": f"their {_page_word(rec)}",
                        "answer": "refused",
                        "may_cost": "the summoner's goodwill"}, now_min=now_min)
        except Exception:
            pass
        rec["outcome"] = "refused"
        rec["refusal_line"] = (line or "").strip()[:220] or None
        _start_return(
            conn, fort_id, rec, locations, roster, player_id, events, now_min,
            stage="return",
            opening=(f"My lord — {rec['target_name']} will not come."
                     if rec["principal"] == player_id else None))


def rmapped_name(roster, cid, fallback):
    m = next((m for m in roster if m["cid"] == cid), None)
    return (m or {}).get("name") or fallback


def _page_word(rec):
    return "handmaid" if "handmaid" in (rec.get("actor_role") or "").lower() \
        else "page"


def _step_report(conn, fort_id, rec, locations, roster, rmap, player_id,
                 events, now_min):
    from db import idle_engine as ie
    from db import drama_engine as de
    if rec["stage"] != AWAITING_TARGET \
            and (ie._notes.get(rec["actor"]) or {}).get("search"):
        return  # still walking home (a freed page's next search is his own)
    page = rec["actor"]
    # THE PAGE HAS REACHED THE LORD (bugs-1124 R3-P5): from then on the fetched soul's errand is
    # HIS room, not the page's heels - a page who leaves (talk closed, dismissed) must not drag her
    # off to a relaunched search. Her follow is retargeted to the lord; the errand finishes on her
    # arrival, or lapses at its deadline (on_pump), or ends when the trail is lost - never a relaunch.
    _fetch_lead = (rec["stage"] in ("lead", AWAITING_TARGET)
                   and rec["outcome"] == "accepted" and bool(rec.get("target")))
    if _fetch_lead and not rec.get("page_arrived") \
            and _co_located(conn, locations, page, rec["principal"]):
        rec["page_arrived"] = True
    _at_lord = _fetch_lead and bool(rec.get("page_arrived"))
    if not _at_lord and not _co_located(conn, locations, page, rec["principal"]) \
            and locations.get(page) != locations.get(rec["principal"]):
        # The page could not reach their master. To a fellow NPC that is
        # the end of it — but a LORD'S report is owed: the silent 'lost'
        # here was live play's page who "slid into the room and stood in
        # the corner" with never a word of the failed fetch. Walk to him
        # again (bounded; the deadline still lapses a hopeless one).
        if rec["principal"] == player_id \
                and rec.get("report_retries", 0) < REPORT_RETRIES \
                and ie._elapsed(rec, now_min, "created_min", "created_tick") <= ERRAND_DEADLINE_MIN:
            if _held_fast(conn, fort_id, page):
                return  # busy this moment; the report keeps
            rec["report_retries"] = rec.get("report_retries", 0) + 1
            opening = None
            if rec["outcome"] == "not_found":
                opening = (f"My lord — I could not find "
                           f"{rec['target_name']}.")
            elif rec["outcome"] == "refused":
                opening = (f"My lord — {rec['target_name']} will not "
                           f"come.")
            decision = {
                "opening": opening,
                "max_rooms": ERRAND_MAX_ROOMS,
                **_report_why(rec, True),
            }
            if rec["stage"] == "lead" and rec["outcome"] == "accepted" and rec.get("target"):
                decision["trailer_cid"] = rec["target"]
                decision["trailer_name"] = rec.get("target_name")
                decision["fetched_cid"] = rec["target"]
                decision["fetched_name"] = rec.get("target_name")
            if rec.get("principal_room") \
                    and locations.get(rec["principal"]) == rec["principal_room"]:
                decision["direct_room"] = rec["principal_room"]  # he has not moved
            ie._begin_search(conn, fort_id, page, rec["actor_name"],
                             {"is_player": True, "name": "the lord"},
                             decision,
                             locations, roster, player_id, events, now_min)
            return
        # the summoned soul's tail on the page / the principal ends with the
        # errand (Carbon r2 P5): left live, she trailed him 180 minutes for nothing
        _lf_g = (ie._notes.get(rec.get("target")) or {}).get("follow") or {}
        if rec.get("target") and _lf_g.get("reason") == "summons" \
                and _lf_g.get("t_cid") in (page, rec["principal"]):
            ie._end_follow(conn, rec["target"], now_min)
        rec["outcome"] = rec["outcome"] or "lost"
        rec["stage"] = "done"
        rec["done_min"] = now_min
        rec["done_tick"] = ie._pulse_tick["n"]
        # The last exit must not be mute: the retries are spent (or the
        # principal is an NPC) — the page KEEPS the undelivered word (ask
        # him later and it's in his memory), and for a LORD'S errand the
        # word itself goes into the house's queue: he (or whoever of the
        # house is free) brings it by mouth when the lord can be found —
        # never a narrator's toast (2026-09-23, db/word.py).
        if rec["principal"] == player_id:
            _errand_word(conn, rec, now_min)
        try:
            ie._write_event_memory(
                conn, page,
                f"{rec['actor_name']} never managed to bring "
                f"{rec['principal_name']} word of {rec['target_name']}.",
                now_min)
        except Exception:
            pass
        return
    room = locations.get(rec["principal"]) if _at_lord else locations.get(page)
    principal_is_player = rec["principal"] == player_id

    if rec["stage"] in ("lead", AWAITING_TARGET) and rec["outcome"] == "accepted":
        # One mover carries the party: the target was carried across each
        # threshold alongside the page. If door law barred them along the way,
        # they were left behind rather than teleported through the locked door.
        target_near = locations.get(rec["target"]) == room
        # A STEP BEHIND (bugs-1124 R-P5): her tail still names this page and
        # she is not yet in the room - the follow lane brings her in (past the
        # lord's own door on the page's word); ending it here cut her loose and
        # the errand read 'strayed'. Keep the follow and judge no outcome yet;
        # the errand's deadline still lapses a hopeless one.
        _fol = (ie._notes.get(rec["target"]) or {}).get("follow")
        if not target_near and _fol and _fol.get("reason") == "summons" \
                and _fol.get("t_cid") in (page, rec["principal"]):
            if _at_lord and _fol.get("t_cid") != rec["principal"]:
                # the page is with the lord: her tail now names HIM (he, not the page, is where
                # she is bound; the page may leave before she comes in)
                _fol["t_cid"] = rec["principal"]
                _fol["t_name"] = rec["principal_name"]
                _fol["is_player"] = rec["principal"] == player_id
            if _at_lord and rec["stage"] != AWAITING_TARGET:
                # the page's part is done: his feet are free (R3 SHOULD), her
                # follow, late admission and this errand's end still run
                rec["stage"] = AWAITING_TARGET
                print(f"[errand] {rec['actor_name']} is free; "
                      f"{rec['target_name']} still on her way")
            return
        # The tail served its purpose — release the summoned soul.
        if _fol:
            ie._end_follow(conn, rec["target"], now_min,
                           note=f"answered {rec['principal_name']}'s "
                                f"summons and was brought before them")
        # the page is still in the room to be seen returning (a freed page
        # may have gone about his business before she came in - Carbon r3)
        _page_here = locations.get(page) == room
        if target_near:
            _admit_late_fetched(rec, player_id)
            if principal_is_player:
                # REMEMBERED: she came at his sending (walk state P4); her
                # summons tail was popped just above
                try:
                    ie.mark_arrived(rec["target"], room, _room_name(conn, room) or "",
                                    rec["principal"], now_min=now_min, why="summons")
                except Exception as exc:
                    print(f"[errand] summons arrival not remembered: {exc}")
            if events is not None and locations.get(player_id) == room \
                    and _page_here:
                events.append(f"({rec['actor_name']} returns — "
                              f"{rec['target_name']} attending.)")
            try:
                ie._write_event_memory(
                    conn, rec["principal"],
                    f"{rec['principal_name']}'s {_page_word(rec)} "
                    f"{rec['actor_name']} fetched {rec['target_name']} "
                    f"to them.", now_min)
            except Exception:
                pass
        else:
            rec["outcome"] = "strayed"
            if events is not None and locations.get(player_id) == room \
                    and _page_here:
                events.append(f"({rec['actor_name']} returns alone — "
                              f"{rec['target_name']} fell away on the walk.)")
    elif rec["outcome"] == "refused":
        _speak(events, locations, player_id, room, rec["actor_name"],
               rec.get("refusal_line")
               and f"My lord — {rec['target_name']} says: "
                   f"\"{rec['refusal_line']}\""
               or f"My lord — {rec['target_name']} will not come.",
               cid=rec["actor"])
        try:
            ie._write_event_memory(
                conn, rec["principal"],
                f"{rec['principal_name']}'s {_page_word(rec)} "
                f"{rec['actor_name']} brought word: {rec['target_name']} "
                f"refused the summons.", now_min)
        except Exception:
            pass
        if not principal_is_player:
            # The slight lands: a shade on the principal's regard, and their
            # next idle turn comes soon, with the memory fresh (the emergent
            # chain — rage, a sharper summons, a hunt — is theirs to choose).
            try:
                de._bump_edge(conn, rec["principal"], rec["target"],
                              "OPINION_OF", -8)
            except Exception:
                pass
            n = ie._note(rec["principal"])
            n["urge"] = max(n.get("urge", 0), 5)
            n["next_after"] = now_min
    elif rec["outcome"] == "not_found":
        _speak(events, locations, player_id, room, rec["actor_name"],
               f"My lord — I could not find {rec['target_name']}.",
               cid=rec["actor"])
        try:
            ie._write_event_memory(
                conn, rec["principal"],
                f"{rec['principal_name']}'s {_page_word(rec)} "
                f"{rec['actor_name']} could not find {rec['target_name']}.",
                now_min)
        except Exception:
            pass
    elif rec["outcome"] == "delivered":
        try:
            ie._write_event_memory(
                conn, rec["principal"],
                f"{rec['principal_name']}'s {_page_word(rec)} "
                f"{rec['actor_name']} carried word to "
                f"{rec['target_name']}.", now_min)
        except Exception:
            pass
    rec["stage"] = "done"
    rec["done_min"] = now_min
    rec["done_tick"] = ie._pulse_tick["n"]


def _errand_facts(rec, lapsed=False):
    """What came of a lord's errand, as plain facts for the teller's mouth."""
    from db.word import tok
    actor, target = tok(rec["actor"]), tok(rec.get("target"))
    if lapsed:
        return [f"The lord's errand to {target} came to nothing by day's "
                f"end."]
    out = rec.get("outcome")
    if out == "refused":
        facts = [f"{target} refused the lord's summons."]
        if rec.get("refusal_line"):
            facts.append(f"{target} said: \"{rec['refusal_line']}\"")
        return facts
    if out == "accepted":
        return [f"{target} answered the lord's summons and came back with "
                f"{actor}, who could not find the lord."]
    if out == "delivered":
        return [f"{actor} carried the lord's word to {target}."]
    return [f"{actor} looked for {target} as the lord bade, and could not "
            f"find them."]


def _errand_word(conn, rec, now_min, lapsed=False):
    try:
        from db import word
        word.send_word(conn, facts=_errand_facts(rec, lapsed=lapsed),
                       subjects=[c for c in (rec.get("target"),) if c],
                       origin_id=rec.get("fort"), scope=word.HERE,
                       kind="errand", bearer=rec["actor"],
                       at_minute=int(now_min))
    except Exception as exc:
        print(f"[errand] word of the errand skipped: {exc}")


def _lapse(conn, rec, now_min, player_id=None, events=None):
    """Nobody finished the errand by evening — it dies, but a PLAYER'S
    errand does not die in silence: the player commanded it, so the feed
    says so and both sides keep the memory (silent-by-design stays true
    for NPC principals only)."""
    from db import idle_engine as ie
    for cid in (rec["actor"],):
        if rec.get("stage") == AWAITING_TARGET:
            break       # a freed page's search is his own business now
        n = ie._notes.get(cid) or {}
        n.pop("search", None)
    tn = ie._notes.get(rec["target"]) or {}
    tn.pop("summons", None)
    _lf = tn.get("follow") or {}
    if _lf.get("t_cid") == rec["actor"] \
            or (_lf.get("reason") == "summons" and _lf.get("t_cid") == rec.get("principal")):
        ie._end_follow(conn, rec["target"], now_min)
    if (rec.get("order") or rec.get("matter")) and rec.get("outcome") is None:
        _order_failed(conn, rec, "The day ran out before the page reached the officer." if rec.get("order")
                      else "The day ran out before the page reached them.")
    rec["outcome"] = rec["outcome"] or "lapsed"
    rec["stage"] = "done"
    rec["done_min"] = now_min
    rec["done_tick"] = ie._pulse_tick["n"]
    if player_id and rec["principal"] == player_id:
        # By mouth, not a toast (2026-09-23): the page seeks the lord and
        # says so himself (db/word.py).
        _errand_word(conn, rec, now_min, lapsed=True)
        try:
            ie._write_event_memory(
                conn, rec["actor"],
                f"The day ran out before {rec['actor_name']} could finish "
                f"{rec['principal_name']}'s errand to {rec['target_name']}.",
                now_min)
            ie._write_event_memory(
                conn, rec["principal"],
                f"{rec['principal_name']}'s {_page_word(rec)} "
                f"{rec['actor_name']}'s errand to {rec['target_name']} "
                f"came to nothing.", now_min)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# The muster reminder (replaces the M2 toast — travel epic M5)
# ---------------------------------------------------------------------------

def page_reminder(conn, events, player_id, line=None, flags=None, why=None):
    """The muster call comes by mouth, not toast: the player's page seeks
    them out and speaks it (the seek machinery's staged approach). No page
    at hand — none kept, dismissed, mid-errand, asleep, another bubble —
    and the word silently lapses; that trade-off IS the mechanic. The HUD's
    pending chip still shows the standing state. `flags` ride the staged
    beat's detail (valet_routine bars the justice verbs over a supper call;
    valet_intro marks the once-ever introduction at delivery).

    NO CANNED WORDS (2026-09-23): callers pass `why` — the plain fact he has
    come to say — and line=None; the opening writer puts it in the page's
    own mouth (idle_engine._write_opening, late, on the background slot).
    `line` survives only for a caller whose words are already the model's."""
    try:
        from db.household_generator import page_of
        from db import idle_engine as ie
        from db import drama_engine as de
        from db import post_engine
        import tick_engine
        page = page_of(conn, player_id)
        if not page:
            return False
        fort = post_engine.place_of_char(conn, player_id)
        if not fort:
            return False
        locations = tick_engine._get_locations()
        roster = de._load_roster(conn, fort)
        m = next((x for x in roster if x["cid"] == page), None)
        if not m:
            return False  # the page is not in this bubble
        now_min = de.now_abs(conn)
        hour = (now_min % 1440) // 60
        day_key = de.date_of_abs(now_min).isoformat()
        if ie._is_asleep(m, hour, day_key) or page_engaged(page):
            return False
        try:
            from db import valet_engine
            if not valet_engine.on_duty(conn, page, now_min):
                return False  # given leave, or holding a fixed post
        except Exception:
            pass
        if locations.get(page) is None:
            try:
                target = ie._schedule_room(conn, fort, page, m, now_min)
                # Settle: sealed check (walk-only epic Part A)
                ie.settle_or_threshold(conn, page, m.get("name"), target,
                                       locations, now_min, "errand")
            except Exception:
                pass
        decision = {"opening": line, "why": why}
        if flags:
            decision["flags"] = dict(flags)
        with ie._PUMP_LOCK:
            applied = ie._begin_search(conn, fort, page, m["name"],
                                       {"is_player": True, "name": "the lord"},
                                       decision, locations, roster, player_id,
                                       events, now_min)
            # HE LEAVES AT ONCE, NOT ON THE NEXT MINUTE. Every movement lane
            # gates on `now_min <= last_step_min`, and _begin_search stamps
            # last_step_min = now_min at birth — so the first step is always
            # deferred to a minute that has not happened yet. The world is
            # frozen unless the player spends time, and /api/idle/pulse
            # advances no clock at all, so a page sent to find a lord who is
            # STANDING STILL never takes a single step. This is the fix
            # start_fetch and start_word have always called; page_reminder was
            # the one _begin_search caller that did not, which is why the
            # page's own once-ever hello was the one that never arrived.
            if applied == "seek:begin":
                _instant_first_step(conn, fort, page, locations, roster,
                                    player_id, events, now_min)
        # And REPORT what actually happened. The return value was discarded, so
        # a caller was told "the word is on its way" even when the hunt came
        # back 'brood' or 'seek:away' and no search note existed — which armed
        # valet_engine's 90-minute retry window against a hunt that was never
        # begun. Named explicitly rather than by truthiness: every one of those
        # refusals is a non-empty string.
        return applied not in (None, "", "brood", "seek:away", "seek:not_here")
    except Exception as exc:
        print(f"[errand] page reminder skipped: {exc}")
        return False


# ---------------------------------------------------------------------------
# The player's commands (API)
# ---------------------------------------------------------------------------

class FetchBody(BaseModel):
    target_cid: str
    line: str | None = None
    # The order was given INSIDE a parley: the picker the client opened on the
    # page's "at once, m'lord" is this same command, spoken instead of
    # right-clicked. The conversation the page is standing in is the very thing
    # sending him out of it, so parley membership must not read as busy — and
    # he must be released from the box, or the next turn drags him back in.
    in_parley: bool = False


class WordBody(BaseModel):
    target_cid: str
    line: str


def _command_context(ignore_parley=False):
    """Everything a player errand needs, or an HTTPException.

    ignore_parley rides straight through to page_engaged — see the law there:
    it is true ONLY for an order given inside the parley the page is standing
    in, never for one dropped on him from outside it."""
    from db.household_generator import page_of
    from db import idle_engine as ie
    from db import drama_engine as de
    from db import post_engine
    import tick_engine
    pid = _player_id(_conn)
    if not pid:
        raise HTTPException(status_code=404, detail={"reason": "no_player"})
    page = page_of(_conn, pid)
    if not page:
        raise HTTPException(status_code=404, detail={"reason": "no_page"})
    locations = tick_engine._get_locations()
    fort = post_engine.place_of_char(_conn, pid)
    # THE LORD'S LIVE PLACE (on-foot P1.2a, S4.3): a keep room or the castle grounds
    # resolve to their fort through the one location-chain resolver - no no_fort in
    # the bailey. At home the household roster rules exactly as before; away (a town,
    # another's castle) the errand is HIS place's, and his page must stand with him
    # there - one left at home is away, never sent across the map.
    # (A lord nowhere on the live map - a fresh load - keeps the home rule.)
    from db import location_chain
    lord_at = locations.get(pid)
    live = location_chain.place_of_location(_conn, lord_at)
    if not fort:
        fort = live
    if not fort:
        raise HTTPException(status_code=409, detail={"reason": "no_fort"})
    home_fort = fort
    away = bool(lord_at and live != fort)
    roster = None
    if away:
        if not live:      # the road, the wild: no place to run an errand in
            raise HTTPException(status_code=409, detail={"reason": "no_fort"})
        if not location_chain.with_each_other(_conn, locations.get(page), lord_at):
            raise HTTPException(status_code=409, detail={"reason": "page_away"})
        fort = live
        if not location_chain.fort_of_location(_conn, live):
            # a town or village: the town's own roster, the page in it
            roster = de._load_settlement_roster(_conn, fort, locations, pid,
                                                extra=(page,))
    if roster is None:
        roster = de._load_roster(_conn, fort)
    rmap = {m["cid"]: m for m in roster}
    if away and page not in rmap:
        # Away at another lord's castle (or straddling a joined town/bailey):
        # his page stands with him (checked above) though the visited castle's
        # household roster never holds him — bring his own record into rmap.
        pm = (next((m for m in de._load_roster(_conn, home_fort)
                    if m["cid"] == page), None) if home_fort else None)
        if pm is None:
            _p_place = location_chain.place_of_location(
                _conn, locations.get(page)) or fort
            pm = next((m for m in de._load_settlement_roster(
                       _conn, _p_place, locations, pid, cap=64, extra=(page,))
                       if m["cid"] == page), None)
        if pm is not None:
            roster = list(roster) + [pm]
            rmap[page] = pm
    if page not in rmap:
        raise HTTPException(status_code=409, detail={"reason": "page_away"})
    if page_engaged(page, ignore_parley=ignore_parley):
        raise HTTPException(status_code=409, detail={"reason": "page_busy"})
    now_min = de.now_abs(_conn)
    hour = (now_min % 1440) // 60
    day_key = de.date_of_abs(now_min).isoformat()
    if ie._is_asleep(rmap[page], hour, day_key):
        raise HTTPException(status_code=409, detail={"reason": "page_asleep"})
    if locations.get(page) is None:
        try:
            target = ie._schedule_room(_conn, fort, page, rmap[page], now_min)
            # Settle: sealed check (walk-only epic Part A)
            ie.settle_or_threshold(_conn, page, rmap[page].get("name"),
                                   target, locations, now_min, "errand")
        except Exception:
            pass
    prow = _one(_conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                {"id": pid})
    return {"pid": pid, "page": page, "fort": fort, "locations": locations,
            "roster": roster, "rmap": rmap, "now_min": now_min,
            "principal_name": (prow[0] if prow else None) or "the lord"}


_PAGE_WHY = {"no_page": "you have no page to send", "no_fort": "you are not in a keep",
             "page_away": "your page is away from the keep", "page_busy": "your page is on another errand",
             "page_asleep": "your page is abed", "no_player": "there is no lord"}


def page_for_order(officer_cid):
    """crime-flow C2.5: (context, why) - may the lord's page carry a sealed order to `officer_cid`
    in this keep NOW? The same tests the Command "Send with a word..." chip meets (_command_context:
    no page / away / busy / asleep), plus the officer being here and not out on a half-day. `why` is
    a plain reason when he cannot ('your page is abed')."""
    from db import idle_engine as ie
    try:
        cc = _command_context()
    except HTTPException as exc:
        r = (exc.detail or {}).get("reason") if isinstance(exc.detail, dict) else ""
        cc = None
        if r == "page_busy" and _page_in_lords_talk():
            # FR8a C7: the page stands in the lord's OWN talk (chamber_theft day 3: he brought the word):
            # the order is given in that very talk, so it is the spoken lane's law (page_engaged)
            try:
                cc = _command_context(ignore_parley=True)
            except HTTPException as exc2:
                r = (exc2.detail or {}).get("reason") if isinstance(exc2.detail, dict) else ""
        if cc is None:
            return None, _PAGE_WHY.get(r or "", "your page cannot go")
    if officer_cid in (cc["pid"], cc["page"]) or officer_cid not in cc["rmap"] \
            or officer_cid in ie._away_cids(_conn, cc["fort"]):
        return None, "the officer is not in the keep"
    if _held_at_sitting(officer_cid, cc["fort"], cc["now_min"]):
        # FR5 (crime-flow scenario run 7): a councillor seated at a sitting is behind the closed hall
        # (council_session's board hold + closed doors); the page hunted 24 rooms, gave up, and the
        # order was lost with no word to the lord. Say so now instead.
        return None, "they sit at the council board; your page cannot reach them until it rises"
    return cc, ""


def _page_in_lords_talk():
    """FR8a C7: does the lord's page stand in the lord's own live talk (main.active_parley_members)?
    FR11d K2: or is he HAILED into it (the lord clicked him, no word said yet: idle_engine._hailed,
    the same set page_engaged reads). mainref, never `import main` (it re-executes main.py)."""
    try:
        import time
        import mainref
        from db.household_generator import page_of
        from db import idle_engine as ie
        _m = mainref.live_main()
        pg = page_of(_conn, _player_id(_conn)) or ""
        if not pg:
            return False
        if pg in (getattr(_m, "active_parley_members", None) or ()):
            return True
        return float(ie._hailed.get(pg) or 0) > time.monotonic()
    except Exception as exc:
        print(f"[errand] page-in-talk check skipped: {exc}")
        return False


def _held_at_sitting(officer_cid, fort_id, now_min):
    """Is `officer_cid` held at the board of this keep's sitting (council_session's unauthored
    `goto` order to the sitting's room, lifted when the table rises)? FR8a C7: the moot's sitting
    too (moot_session summons by the same council hold and closes the hall)."""
    try:
        from db import council_session, moot_session, order_engine as oe
        rooms = set()
        for g in (council_session.gathering(_conn, fort_id, now_min),
                  moot_session.gathering(_conn, fort_id, now_min)):
            if (g or {}).get("room_id"):
                rooms.add(g["room_id"])
        rec = (oe._load(_conn) or {}).get(officer_cid) if rooms else None
        return bool(isinstance(rec, dict) and rec.get("kind") == "goto"
                    and rec.get("room") in rooms and not rec.get("by"))
    except Exception as exc:
        print(f"[errand] sitting hold check skipped: {exc}")
        return False


def start_order(cc, officer_cid, order, field="order"):
    """The page carries a sealed order (`order` = {key, kind, args}) to the officer: a word errand
    whose arrival acts the order (_step_hunt) instead of speaking a line."""
    m = cc["rmap"][officer_cid]
    rec = start_word(_conn, cc["fort"], cc["page"], cc["rmap"][cc["page"]]["name"], cc["pid"],
                     cc["principal_name"], officer_cid, m["name"], "", cc["locations"],
                     cc["roster"], cc["pid"], [], cc["now_min"])
    rec[field] = dict(order)
    if _page_in_lords_talk():       # FR8a C7: he goes from the lord's own talk - out of it, as the spoken lane
        _release_from_parley(cc["page"], cc["rmap"][cc["page"]]["name"])
    return rec


def start_matter(cc, officer_cid, matter):
    return start_order(cc, officer_cid, matter, "matter")


def errand_live(errand_id):
    """Is this errand still walking (not done, no outcome)?"""
    r = _errands.get(errand_id or "")
    return bool(r) and r["stage"] != "done" and r.get("outcome") is None


def _order_failed(conn, rec, why):
    try:
        from db import matter_post
        (matter_post.page_order_failed if rec.get("order") else matter_post.page_matter_failed)(conn, rec, why)
    except Exception as exc:
        print(f"[errand] page failure not recorded: {exc}")


def _release_from_parley(page_cid, page_name):
    """He said he would go — so let him go. The hunt now owns his feet, but
    while he is still a member of the open parley the bid lane keeps handing
    him turns and the castle pass keeps standing him at his lord's elbow: the
    same "walked to the door and came straight back" the spoken lane already
    learned. No room is picked for him (parley_turn's `errand_exit` law): the
    search has already routed his first step toward the quarry."""
    try:
        from db import idle_engine as ie
        ie.release_hailed(page_cid)    # FR11d K2: a hail with no word yet holds him 240 s otherwise
    except Exception as exc:
        print(f"[errand] hail release skipped: {exc}")
    try:
        import mainref
        _m = mainref.live_main()
        if _m is None:
            return
        _m.active_parley_members.discard(page_cid)
        _m._drop_seek_state(page_cid)  # out of the circle: his seek state goes (review C5)
        print(f"[errand] {page_name} leaves the parley on the errand")
    except Exception as exc:
        print(f"[errand] parley release skipped: {exc}")


def _validate_target(cc, target_cid):
    from db import idle_engine as ie
    if target_cid == cc["pid"] or target_cid == cc["page"]:
        raise HTTPException(status_code=422, detail={"reason": "bad_target"})
    # AWAY IS ASKED BEFORE THE ROSTER: a servant on her half-day stays in the keep's roster (she
    # is anchored there, and the Fetch picker lists her), so the roster test alone would send the
    # page after a soul who is down at her kin's (db/outings.py).
    if target_cid in ie._away_cids(_conn, cc["fort"]):
        raise HTTPException(status_code=409, detail={"reason": "target_away"})
    m = cc["rmap"].get(target_cid)
    if not m:
        raise HTTPException(status_code=409, detail={"reason": "not_here"})
    return m


@router.post("/api/errand/fetch")
def errand_fetch(body: FetchBody):
    # FR11d K2: the server decides whether the page stands in the lord's own talk (or is hailed
    # into it); the client's flag alone would pull him out of an NPC-NPC scene elsewhere.
    _in_talk = bool(body.in_parley or _page_in_lords_talk())
    cc = _command_context(ignore_parley=_in_talk)
    m = _validate_target(cc, body.target_cid)
    events = []
    rec = start_fetch(_conn, cc["fort"], cc["page"],
                      cc["rmap"][cc["page"]]["name"], cc["pid"],
                      cc["principal_name"], body.target_cid, m["name"],
                      cc["locations"], cc["roster"], cc["pid"], events,
                      cc["now_min"], line=body.line)
    if _in_talk:
        _release_from_parley(cc["page"], cc["rmap"][cc["page"]]["name"])
    # chip-audit leftover: the arm the fetch let go of is said (deeds wire).
    _rel_deed = released_arm_deed(_conn, rec)
    return {"ok": True, "errand": public_state(rec), "events": events,
            "message": f"({rec['actor_name']} bows and slips away to find "
                       f"{m['name']}.)",
            "deeds": [_rel_deed] if _rel_deed else []}


@router.post("/api/errand/word")
def errand_word(body: WordBody):
    cc = _command_context()
    m = _validate_target(cc, body.target_cid)
    if not (body.line or "").strip():
        raise HTTPException(status_code=422, detail={"reason": "empty_line"})
    events = []
    rec = start_word(_conn, cc["fort"], cc["page"],
                     cc["rmap"][cc["page"]]["name"], cc["pid"],
                     cc["principal_name"], body.target_cid, m["name"],
                     body.line, cc["locations"], cc["roster"], cc["pid"],
                     events, cc["now_min"])
    return {"ok": True, "errand": public_state(rec), "events": events,
            "message": f"({rec['actor_name']} takes your words and slips "
                       f"away to find {m['name']}.)"}


@router.get("/api/errand/state")
def errand_state():
    pid = _player_id(_conn)
    if not pid:
        return {"errand": None}
    return {"errand": public_state(last_errand_of(pid))}


@router.get("/api/errand/page")
def errand_page():
    """Who carries the player's errands (probe/UI hook)."""
    from db.household_generator import page_of
    pid = _player_id(_conn)
    page = page_of(_conn, pid) if pid else None
    if not page:
        return {"page": None}
    row = _one(_conn, "MATCH (c:Character {id: $id}) RETURN c.name",
               {"id": page})
    return {"page": {"cid": page,
                     "name": (row[0] if row else None) or "the page"}}
