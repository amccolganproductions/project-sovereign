"""
war_field.py — the witnessed field (war epic M6).

The ledger (war_engine) decides; this module is where the player STANDS in
the deciding. Doctrine, inherited whole:

  * THE LEDGER NEVER LEARNS WHERE THE PLAYER IS STANDING — it only ever
    learns what he has already done, as an idempotent keyed fact. Presence
    is read ONLY by live-tick hooks (arm_battle) and the HTTP layer; the
    daily replay path branches on written facts alone (battle_pending,
    oration, present), so N daily ticks == one N-day jump survives M6.
    Catch-up windows had no client running, so no player stood at any
    field — the absence of the fact is itself the correct replay.
  * Every roll is h01 on "purpose|war|day|..." keys — never wall clock,
    never engagement time, never character_locations.
  * Numbers never cross the API boundary; the scene speaks sentences.
  * The session is ONE persisted blob (war_state["field"]); every act is
    a single-statement SET; a stale chip gets a canned deflection, never
    an error; refresh/crash/restart resumes at the stored phase.
  * Skipping the scene is never punished — craven consequences attach
    only to CHOSEN stations and flight.
"""
import json
import re
import zlib

from db import war_engine as we
from db import death_engine as de


CRAMPED_EXCLUSIONS = frozenset({
    "cave", "mine", "mineshaft", "dungeon", "toll", "tollgate", "tollhouse", "tavern", "inn", "shop", "house",
    "farmhouse", "chapel", "church", "temple", "monastery", "hermitage", "shrine", "abbey", "priory",
    "ruin", "ruined", "cabin", "hut", "shack", "kiln", "lighthouse", "outpost", "hideout", "cove", "mill",
    "smith", "smithy", "bakery", "stall", "hall", "chamber", "crypt", "vault", "cellar", "prison", "gaol",
    "cottage", "shipwreck", "witch", "logging", "quarry", "scavenger", "watchtower", "tower", "tomb",
    "barrow", "keep", "gatehouse", "camp",
})
_CRAMPED_TYPES = frozenset({
    "Mine", "Traveler's Inn", "Room", "Window", "AssetPoint", "Hamlet", "Toll House",
    "Dungeon", "Cave", "Tavern", "Inn", "Shop", "House", "Chapel", "Church", "Temple",
})
_OPEN_POI_TERMS = ("ancient battlefield", "battlefield", "crossing", "ford", "bridge",
                   "pasture", "meadow", "plains", "plain", "heath", "fields", "field", "downs", "moor", "grassland")


# ---------------------------------------------------------------------------
# Knobs (registry: cached-crunching-gosling.md — FINAL at M11)
# ---------------------------------------------------------------------------

RIDE_ANNOUNCE_LEAD_DAYS = 5
FIELD_DOWNED_CHANCE = 0.5          # share of fated falls surfaced as saveable
FIELD_SAVE_P = {"line": 0.60, "reserve": 0.45}   # rear: no chip
STATION_MODS = {"line": -15, "reserve": 0, "hang_back": +20}
DESTRIER_SURVIVAL_BONUS = 8        # personal roll edge on a warhorse (lowers wound/capture/death risk)
DESTRIER_CHARGE_BONUS = 0.5        # modest charge-phase margin edge
DESTRIER_CHARGE_SAVE_BONUS = 0.08  # modest edge riding to stand over a downed man
BAND_UNSCATHED, BAND_MINOR, BAND_GRAVE = 55, 35, 15
FIELD_DEATH_P = 0.5                # within line ^ lost ^ total < 0
WOUND_MINOR_HEALTH = -10
WOUND_GRAVE_HEALTH = -25
WOUND_HEALTH_FLOOR = 15            # the arrive_party clamp precedent
SAVED_OPINION = 40
SAVED_TRUST = 30
SAVED_HEALTH_COST = -25            # carried off the field, not walking home
CRAVEN_OPINION = -5                # hang_back — the men saw where you stood
FLED_OPINION = -10                 # liege + marshal; the story rides home
CAPTIVITY_RELEASE_DAYS = 30
RANSOM_COUNT = 12000               # £50 — the epic's rank table (pence)
# Spoils of a won field (finances M4): the player's own share, in pence.
SPOILS_PENCE_PER_BANNER = 2        # of the ENEMY banners engaged
SPOILS_STATION_MULT = {"line": 1.5, "command": 1.25, "reserve": 0.75}
SPOILS_MIN, SPOILS_MAX = 24, 960   # 2s floor, £4 ceiling
SPOILS_ITEM_P_TABLE = True         # trade_catalog.SPOILS carries the odds
ORATION_DC = 50
ORATION_TRAIT_MODS = (
    ("gregarious", 10), ("shy", -10), ("brave", 8), ("craven", -8),
    ("stuttering", -6), ("lunatic", -6), ("lisping", -3),
    ("arrogant", 3), ("humble", 2),
)


# ---------------------------------------------------------------------------
# Arithmetic — the meet is knowable to the day, read-side, zero writes.
# ---------------------------------------------------------------------------

def next_campaign_day(war_id, today_ord):
    """The war's next stagger day STRICTLY after today — pure arithmetic
    (war_engine._run_day dispatches _campaign_week on exactly this)."""
    r = zlib.crc32(war_id.encode()) % we.EVAL_PERIOD_DAYS
    return today_ord + ((r - today_ord) % we.EVAL_PERIOD_DAYS
                        or we.EVAL_PERIOD_DAYS)


def is_campaign_day(war_id, day_ord):
    return day_ord % we.EVAL_PERIOD_DAYS == \
        zlib.crc32(war_id.encode()) % we.EVAL_PERIOD_DAYS


def _today(conn):
    row = we._one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def _now_min(conn):
    row = we._one(conn, "MATCH (g:GameState) RETURN g.current_date, "
                        "g.current_time")
    if not row or row[0] is None:
        return 0
    return row[0].toordinal() * 1440 + int(row[1] or 480)


# ---------------------------------------------------------------------------
# Presence — read by LIVE hooks only, never by the daily replay path.
# ---------------------------------------------------------------------------

def _goal_county(conn, war):
    """The county the ledger says the armies meet in: the goal fort's
    containing county (the same resolution the march targets). Real
    openings always pick county goals; odd fixtures degrade gracefully."""
    try:
        fort = we._county_fort(conn, war["goal_title"])
        if not fort:
            return None
        row = we._one(conn, "MATCH (n:LocationNode {id: $f}) RETURN n.type",
                      {"f": fort})
        if row and row[0] == "County":
            return fort   # _county_fort fell back to the seat itself
        row = we._one(conn, "MATCH (c:LocationNode)-[:CONTAINS]->"
                            "(f:LocationNode {id: $f}) "
                            "WHERE c.type = 'County' RETURN c.id LIMIT 1",
                      {"f": fort})
        return row[0] if row else None
    except Exception:
        return None


def _player_county(conn):
    """Walk the player's graph-persisted LOCATED_IN up the CONTAINS chain
    to a County (<= 8 hops; travel arrivals write the edge, so this works
    headlessly too)."""
    row = we._one(conn, "MATCH (p:Character)-[:LOCATED_IN]->(n:LocationNode) "
                        "WHERE 'Player' IN p.roles RETURN n.id, n.type "
                        "LIMIT 1")
    if not row:
        return None
    node, ntype = row[0], row[1]
    for _ in range(8):
        if ntype == "County":
            return node
        parent = we._one(conn, "MATCH (a:LocationNode)-[:CONTAINS]->"
                               "(b:LocationNode {id: $b}) "
                               "RETURN a.id, a.type LIMIT 1", {"b": node})
        if not parent:
            return None
        node, ntype = parent[0], parent[1]
    return None


def _player_side(conn, war, det=None):
    """'attacker' | 'defender' | None for the player in `war` (own war, ally,
    or vassal summons). Delegates to war_engine.player_war_side when present,
    else checks summons and all player-held titles."""
    if not war:
        return None
    fn = getattr(we, "player_war_side", None)
    if callable(fn):
        side = fn(conn, war, det)
        if side in ("attacker", "defender"):
            return side
    d = det if det is not None else we._det(war.get("detail"))
    side = (d.get("summons") or {}).get("side")
    if side in ("attacker", "defender"):
        return side
    _pid, ptitles = we._player_and_titles(conn)
    tset = set(ptitles or ())
    if not tset:
        return None
    if war.get("attacker_title") in tset:
        return "attacker"
    if war.get("defender_title") in tset:
        return "defender"
    allies = d.get("allies") or {}
    if tset & (set(allies.get("attacker") or ()) | set(d.get("atk_allies") or ())):
        return "attacker"
    if tset & (set(allies.get("defender") or ()) | set(d.get("def_allies") or ())):
        return "defender"
    return None


def _front_counties(conn, war):
    """Counties where a battle for `war` can stand: the goal county, an active
    siege's target county, the attacker's advance target county, or the county
    where both active hosts share contact."""
    out = set()
    goal = _goal_county(conn, war)
    if goal:
        out.add(goal)
    try:
        det = we._det(war.get("detail"))
        sg = det.get("siege") or {}
        if sg.get("invest_day") and not sg.get("fallen_day"):
            tloc = sg.get("target_loc") or (
                we._county_fort(conn, sg["target_title"]) if sg.get("target_title") else None)
            sc = we._county_of(conn, tloc) if tloc else None
            if sc:
                out.add(sc)
        hosts = we._hosts_of(conn, war["id"])
        ha, hd = hosts.get("attacker"), hosts.get("defender")
        if ha and hd and ha.get("state") != "disbanded" and hd.get("state") != "disbanded":
            today = _today(conn)
            for d in (today, next_campaign_day(war["id"], today)):
                ca = we.host_county_on(conn, ha, d)
                if ca and ca == we.host_county_on(conn, hd, d):
                    out.add(ca)
            from db import host_orders
            oa = host_orders.effective_order(ha, today)
            if oa.get("kind") == "advance" and oa.get("target_loc"):
                tc = we._county_of(conn, oa["target_loc"])
                if tc:
                    out.add(tc)
    except Exception:
        pass
    return out


def player_at_front(conn, war):
    pcounty = _player_county(conn)
    return bool(pcounty) and pcounty in _front_counties(conn, war)


def _serving_wars(conn):
    """Raging Tier-A wars the player's banners serve, lowest id first."""
    out = []
    try:
        _pid, ptitles = we._player_and_titles(conn)
        tset = set(ptitles or ())
        for w in we.active_wars(conn):
            if w.get("status") != "raging" or w.get("tier") != "A":
                continue
            det = we._det(w["detail"])
            answered = (det.get("summons") or {}).get("answer") in \
                ("answer_call", "send_banners")
            allies = det.get("allies") or {}
            ally_t = (set(allies.get("attacker") or ()) | set(allies.get("defender") or ())
                      | set(det.get("atk_allies") or ()) | set(det.get("def_allies") or ()))
            own_war = bool(we._player_belligerent(conn, w)) or (
                w.get("attacker_title") in tset or w.get("defender_title") in tset
                or bool(tset & ally_t))
            # Military options: the lord's OWN war needs no summons — he is
            # the belligerent; the field arms when he rides to the front.
            if answered or own_war:
                out.append(w)
    except Exception:
        return []
    return sorted(out, key=lambda w: w["id"])


# ---------------------------------------------------------------------------
# The session — ONE blob in war_state; the phase cursor only advances.
# ---------------------------------------------------------------------------

_PHASES = ("dawn", "oration", "station", "clash1", "clash2", "clash3",
           "resolve", "aftermath", "done")


def _session(conn, state=None):
    st = state if state is not None else we._load_state(conn)
    return st.get("field") or None


def _save_session(conn, sess, state=None):
    st = state if state is not None else we._load_state(conn)
    st["field"] = sess
    we._save_state(conn, st)


def war_field_holds(conn):
    """Souls the pending-death drain must leave lying on the field while
    the scene is live (the save chip's window, and the dying man's night).
    Merged into `blocked` by the tick; process_pending_deaths itself is
    untouched (the death-probe contract)."""
    try:
        fs = _session(conn)
        if not fs or fs.get("done"):
            return set()
        return set(fs.get("holds") or [])
    except Exception:
        return set()


def _journal(conn, text, dedup):
    pid, _t = we._player_and_titles(conn)
    if pid:
        we._journal(conn, pid, text, dedup)


def lord_destrier(conn, pid=None, today_ord=None):
    """Non-lame destrier ridden by the lord on the field (active mounted journey horse first,
    else primary/available destrier from stables.available_mounts), or None."""
    if conn is None:
        return None
    if not pid:
        pid, _t = we._player_and_titles(conn)
    if not pid:
        return None
    today = _today(conn) if today_ord is None else int(today_ord)
    try:
        from db import stables as _st_wf
    except Exception:
        return None
    try:
        row = we._one(conn, "MATCH (g:GameState) RETURN g.journeys")
        rows = json.loads(row[0]) if (row and row[0]) else []
    except Exception:
        rows = []
    for j in rows if isinstance(rows, list) else []:
        if not isinstance(j, dict) or j.get("v") != 2 or not j.get("is_player") or j.get("mode") != "horse":
            continue
        h = j.get("horse")
        if not isinstance(h, dict) or str(h.get("breed") or "").lower() != "destrier":
            continue
        iid = str(h.get("item_id") or "")
        if iid:
            irow = we._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.name, i.blob", {"i": iid})
            if irow:
                hm = _st_wf.horse_meta(irow[1], iid, name=irow[0] or "", today_ord=today)
                if hm["is_lame"] or hm["stabled"]:
                    continue
        lame_day = int(h.get("lame_until_day") or 0)
        if not h.get("is_lame") and (lame_day <= 0 or lame_day <= today):
            name = str(h.get("given_name") or "").strip() or str(h.get("name") or "").strip() or "your destrier"
            return {"item_id": iid, "name": name, "coat": str(h.get("coat") or ""), "breed": "destrier"}
    try:
        for m in _st_wf.available_mounts(conn, pid, today_ord=today):
            if m.get("breed") == "destrier":
                name = str(m.get("given_name") or "").strip() or str(m.get("name") or "").strip() or "your destrier"
                return {"item_id": str(m.get("item_id") or ""), "name": name,
                        "coat": str(m.get("coat") or ""), "breed": "destrier"}
    except Exception as exc:
        print(f"[field] destrier check skipped: {exc}")
    return None


def destrier_charge_bonus(has_destrier, station="line"):
    """Modest deterministic charge bonus for riding a destrier in the line or reserve."""
    return DESTRIER_CHARGE_BONUS if (has_destrier and station in ("line", "reserve")) else 0.0


def _destrier_charge_line(destrier):
    """Crisp 1-sentence battle narration naming the warhorse."""
    if not isinstance(destrier, dict):
        return ""
    raw = str(destrier.get("name") or "").strip()
    if not raw or raw.lower() in ("a riding horse", "your destrier"):
        return "Your destrier drives hard into the shock, shoulder and iron clearing room in the press."
    return f"Under you, {raw} drives hard into the shock, shoulder and iron clearing room in the press."


# ---------------------------------------------------------------------------
# The tick hook — finalize yesterday's scene, then arm today's field.
# LIVE-ONLY (tick_engine pre-pass); the daily replay never comes here.
# ---------------------------------------------------------------------------

def arm_battle(conn, today_ord, events=None):
    _finalize_stale(conn, today_ord)
    for war in _serving_wars(conn):
        det = we._det(war["detail"])
        if not is_campaign_day(war["id"], today_ord):
            continue
        if int(det.get("last_campaign_day") or 0) >= today_ord:
            continue   # this week already fought (inline, earlier tick)
        bp = det.get("battle_pending") or {}
        if int(bp.get("day") or 0) == today_ord:
            return war["id"]   # already armed today — idempotent
        hosts = we._hosts_of(conn, war["id"])
        ha, hd = hosts.get("attacker"), hosts.get("defender")
        if not ha or not hd or ha["state"] == "disbanded" \
                or hd["state"] == "disbanded":
            continue
        if not player_at_front(conn, war):
            continue
        # Realm Statecraft 1.4: only a week the ledger would fight anyway
        # (contact, or the default posture's skirmish) arms a field; the
        # mode is recorded so the resolution can never read it differently.
        mode = we.week_mode(conn, war, ha, hd, today_ord)
        if not mode:
            continue
        det["battle_pending"] = {"day": today_ord, "mode": mode}
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                     {"id": war["id"], "d": json.dumps(det)})
        # Mint the ground at dawn (not at take-your-place): the player can
        # walk the line before he stands in it, and the client knows where
        # to carry him.
        try:
            ensure_field(conn, war)
        except Exception as exc:
            print(f"[field] dawn field mint skipped: {exc}")
        goal = we._strip(det.get("goal_name", "the field"))
        line = f"The lines are forming beneath {goal}."
        _journal(conn, line, f"field_armed_{war['id']}_{today_ord}")
        if events is not None:
            events.append(line)
        return war["id"]
    return None


def _finalize_stale(conn, today_ord):
    """A session left open past its day closes quietly: holds release (the
    queued fates land at their original minutes), one neutral line, NO
    craven mark — skipping the scene is never punished."""
    st = we._load_state(conn)
    sess = st.get("field") or None
    if not sess:
        return
    if sess.get("done"):
        # Belt and braces: a done session must never still hold men on
        # the field (any terminal path that forgot owes them the road).
        if sess.get("stash") and int(sess.get("day") or 0) < today_ord:
            _unstash_cast(conn, sess)
            _save_session(conn, sess, state=st)
        return
    if int(sess.get("day") or 0) >= today_ord:
        return
    sess["done"] = True
    sess["holds"] = []
    if not sess.get("outcome"):
        _journal(conn, "The field was fought while you kept to the camp.",
                 f"field_kept_camp_{sess.get('war_id')}_{sess.get('day')}")
    _unstash_cast(conn, sess)
    _save_session(conn, sess, state=st)


# ---------------------------------------------------------------------------
# Captivity — the minimal honest stub (M8 owns the full loop). Begun by the
# personal roll; ended by the day count OR the peace, whichever is sooner.
# The release runs in war_engine._run_day gated ONLY on the live-written
# blob/edge — absent worlds carry neither, so replay is untouched.
# ---------------------------------------------------------------------------

def captivity_state(conn, state=None):
    st = state if state is not None else we._load_state(conn)
    return st.get("captivity") or None


def _captivity_begin(conn, war, day_ord, state, captor=None, line=None,
                     locations=None, teardown_note=None,
                     days=CAPTIVITY_RELEASE_DAYS, cause="war"):
    """`captor` / `line`: the sally port names the besieger and its own journal prose; the defaults are the field's."""
    pid, ptitles = we._player_and_titles(conn)
    if not pid:
        return
    det = we._det(war["detail"]) if war else {}
    if not captor and war:
        side = _player_side(conn, war, det)
        captor = war["defender_title"] if side == "attacker" \
            else war["attacker_title"]
    if not captor or captor in set(ptitles or ()):
        return
    # D3: the edge through the dungeon's one door. It leads him away too:
    # active parleys/holds are torn down, then both LOCATED_IN and live
    # character_locations move to the captor's seat.
    from db import dungeon
    cause_k = str(cause or "war")
    hold_days = max(1, int(days or CAPTIVITY_RELEASE_DAYS))
    until_d = int(day_ord) + hold_days
    wid = "" if cause_k == "hostage" else str((war or {}).get("id") or "")
    fresh = dungeon.capture(conn, pid, captor, day_ord, cause_k,
                            war_id=wid, ransom=RANSOM_COUNT,
                            locations=locations,
                            teardown_note=teardown_note or "the lord was taken captive",
                            until_day=(until_d if cause_k == "hostage" else 0))
    # The 30-day cap stays for war captives; hostages keep their `days` term.
    state["captivity"] = {"war_id": wid, "captor_top": captor,
                          "since_day": int(day_ord), "until_day": until_d,
                          "cause": cause_k}
    state["ward"] = ""
    if fresh and cause_k != "hostage":
        # ...and the captor chooses his demand (price or ransom) in person.
        try:
            captor_cid = dungeon.ruler_of_title(conn, captor)
            if captor_cid:
                dungeon.on_player_captured(conn, captor_cid, pid, day_ord,
                                           cause=cause_k)
        except Exception as exc:
            print(f"[war] the captor's demand skipped: {exc}")
    default_line = (
        f"Taken as a hostage for {hold_days} days; until the term runs out, their roof is yours."
        if cause_k == "hostage" else
        "Taken on the field. There will be a ransom asked; until it is answered, their roof is yours.")
    _journal(conn, line or default_line,
             f"{'hostage' if cause_k == 'hostage' else ('sally_captured' if line else 'field_captured')}_{wid or captor}_{day_ord}{'_' + str(dungeon._now_min(conn)) if line else ''}")


def captivity_release(conn, day_ord, state, events=None):
    """Called from war_engine._run_day. Ends captivity at the day count or
    when the peace already freed the edge; idempotent; re-homes the player
    to his own seat."""
    cap = state.get("captivity") or None
    if not cap:
        return
    pid, _t = we._player_and_titles(conn)
    if not pid:
        state.pop("captivity", None)
        return
    edge = we._one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->"
                         "(:TitleNode) RETURN p LIMIT 1", {"c": pid})
    if edge and int(cap.get("until_day") or 0) > day_ord:
        return   # still held, still owed
    # D3: through the dungeon's door (edge, state, a ransom in flight); the
    # lord's own road home is below (his primary seat).
    try:
        from db import dungeon
        dungeon.release(conn, pid, "term", day_ord, send_home=False)
    except Exception as exc:
        print(f"[war] captivity release through the dungeon failed: {exc}")
        if edge:
            conn.execute("MATCH (c:Character {id: $c})-[p:PRISONER_OF]->"
                         "(:TitleNode) DELETE p", {"c": pid})
    state.pop("captivity", None)
    where = "free"      # home (his own seat) | outside (a siege still stands round it) | free (no seat to go to)
    try:
        from player_api import primary_seat
        seat_tid, _county = primary_seat(conn, pid)
        seat = (seat_tid,) if seat_tid else None
        fort = we._county_fort(conn, seat[0]) if seat else None
        if fort:
            # EVERY release goes through the headless placer (both stores), never a raw edge write, never onto a
            # County node, never into a besieged enclosure: a besieged or fort-less seat -> a real place outside.
            from db import war_leaguer as wl, heir_travel
            ftype = (we._one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.type", {"i": fort}) or [None])[0]
            besieged = any(f == fort for _w, _d, _s, f in wl._live_sieges(conn))
            target = fort if (ftype == "Fortification" and not besieged) else wl.outside_place(conn, fort)
            if target:
                heir_travel.place_player_headless(conn, pid, target, reason="released from captivity")
                where = "home" if target == fort else ("outside" if besieged else "free")
            else:
                print("[war] release: no free place outside the lines; he stays where he stands")
            state["ward"] = ""   # the caller saves THIS dict: a stale latch must not be written back
            import move_engine
            move_engine._ward[0] = ""
    except Exception:
        pass
    # (narration, not a soul's line: true to where he lands - his own seat, or a place outside a siege still standing)
    line = {"home": "You are given a horse and the road. Your captivity is over, and the road brings you home.",
            "outside": "You are given a horse and the road. Your captivity is over, but your seat is still under "
                       "siege; you come to rest outside the lines.",
            "free": "You are given a horse and the road. Your captivity is over."}[where]
    _journal(conn, line, f"captivity_release_{cap.get('war_id')}_{day_ord}")
    if events is not None:
        events.append({"home": "You come home from captivity.",
                       "outside": "You are free, outside the siege lines.",
                       "free": "You are free of captivity."}[where])


def travel_refused(conn):
    """The travel planner asks: a captive plans no journeys."""
    try:
        return captivity_state(conn) is not None
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Petition support (religion_mechanics calls in)
# ---------------------------------------------------------------------------

def shrive_context(conn):
    """True when the shriving line is open: a live session before the
    charge, or the eve of an announced meet with the player at the front."""
    sess = _session(conn)
    if sess and not sess.get("done") and sess.get("phase") in \
            ("dawn", "oration", "station"):
        return True
    for war in _serving_wars(conn):
        if player_at_front(conn, war):
            return True
    return False


def mark_shriven(conn):
    st = we._load_state(conn)
    sess = st.get("field") or None
    if sess and not sess.get("done"):
        sess["shriven"] = True
        st["field"] = sess
    else:
        st["field_prep"] = {"shriven": True}
    we._save_state(conn, st)


def bless_target_host(conn, cid=None):
    """The host `cid`'s (or the player's) banners ride with — bless_host writes here."""
    pid, _pt = we._player_and_titles(conn)
    if cid and str(cid) != str(pid or ""):
        tset = {r[0] for r in we._rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"c": str(cid)})}
        fb = (None, None)
        for war in sorted(we.active_wars(conn), key=lambda w: w["id"]) if tset else ():
            if war.get("status") != "raging": continue
            side = ("attacker" if (war.get("attacker_title") in tset or (tset & set(we.war_allies(war, "attacker"))))
                    else ("defender" if (war.get("defender_title") in tset or (tset & set(we.war_allies(war, "defender")))) else ""))
            host = (we._hosts_of(conn, war["id"]) or {}).get(side) if side else None
            if host and host["state"] != "disbanded":
                if not we._det(host.get("detail")).get("blessed"): return war, host
                if fb == (None, None): fb = (war, host)
        return fb
    for war in _serving_wars(conn):
        det = we._det(war["detail"])
        side = _player_side(conn, war, det) or ""
        hosts = we._hosts_of(conn, war["id"])
        host = hosts.get(side)
        if host and host["state"] != "disbanded":
            return war, host
    return None, None


# ---------------------------------------------------------------------------
# Content — the passage library. Canned by doctrine (NO_LLM parity); the
# oration performance and the dying man's parley are the ONLY LLM touches,
# wired in main.py. Register: concrete, unliterary, no numbers, 1066.
# ---------------------------------------------------------------------------

DAWN_OPENERS = (
    "The line forms in the grey before sunup, on trampled winter wheat. "
    "Men breathe into their hands and say little. Across the low ground "
    "the enemy stand under their banners; you cannot hear them, though "
    "now and then the wind brings a horn.",
    "They are drawn up before first light, shield to shield along the "
    "hedge-line, and the holy man walks the front with a hand raised "
    "over each rank. Men reach out to touch a sleeve as it passes. Over the field the other "
    "host is a dark hem on the hill, wider than you hoped.",
)

ORATIONS = (
    "No long words. They are on our ground. Put them off it, and sleep "
    "in your own straw within the month.",
    "Keep your shields together and your feet under you. The man beside "
    "you is worth more than any banner on that hill. Hold him up and he "
    "will hold you.",
    "You know what they came for. It is behind you — the roofs, the "
    "byres, the holy house. There is nowhere to go back to that they will "
    "not follow. So we finish it here.",
)

ORATION_RECEPTION = {
    "success": "The word goes down the line like heat from a fire. Men "
               "stand straighter; somewhere a spear-butt begins to beat "
               "the ground, and then a hundred.",
    "partial_success": "Near you, men nod. Further off they did not hear "
                       "it, but they see the nodding, and that carries "
                       "too.",
    "partial_failure": "The words go out and fall somewhere short. The "
                       "line stays quiet, saving its breath.",
    "full_failure": "A voice from the rear ranks says something you half "
                    "hear, and the laughter that follows is not kind. "
                    "The sergeants shout it down.",
}

# (phase, player_won) -> variants. Selection h01("passage|war|day|n").
PASSAGES = {
    ("charge", True): (
        "The horns go and the line walks, then runs. The ground is longer "
        "than it looked. Their first rank does not take the shock — it "
        "folds around a fallen horse and comes open, and the men beside "
        "you push into the gap shouting each other's names. You keep your "
        "feet. For a while that is the whole of your thinking: keep your "
        "feet.",
        "The charge goes in under a sound like weather. Their line bends "
        "back a spear's length, then another, and the men around you "
        "smell it and lean harder. Someone's blood is on your cheek and "
        "you do not know whose.",
    ),
    ("charge", False): (
        "The horns go and the line runs, and their line does not move. "
        "It is like riding into a barn door. The push comes back down "
        "the field at you, and the shouting on their side has an "
        "appetite in it.",
        "The charge breaks on their shields. You hear it fail — the "
        "shock, then no give, then the grinding. A horse goes down "
        "screaming somewhere on the left and men climb over it to keep "
        "their footing.",
    ),
    ("press", True): (
        "The middle of the field is a slow crush, shield on shield, no "
        "room to swing. Twice their side heaves; twice it comes to "
        "nothing. You can feel the day tilting, the way a cart tilts "
        "before it goes.",
        "The press is close work, elbows and knife-hilts and men "
        "breathing in each other's faces. Step by step it goes your way. "
        "The man in front of you is suddenly not there, and the line "
        "walks forward over the place he stood.",
    ),
    ("press", False): (
        "The middle of the field is a slow crush, shield on shield, no "
        "room to swing. The push comes twice from their side, and the "
        "second time your line gives a step, and then another. A man "
        "ahead of you goes down under the boards and does not come up.",
        "In the press the day starts going back to them, pace by pace. "
        "The ground taken in the morning is sold again by noon, and "
        "everyone in the crush knows the price is not even.",
    ),
    ("break", True): (
        "Their line does not fall back; it comes apart. Men throw down "
        "whatever is heavy and run for the trees, and the shouting moves "
        "away from you and leaves the field strangely quiet. Around your "
        "feet the wounded of both sides are calling for water in the "
        "same words.",
        "It ends the way a rope ends — fraying, then all at once. Their "
        "banners tip and vanish, and the men who carried them are just "
        "men running. Yours stand where they are, too spent to cheer "
        "properly, and lean on each other.",
    ),
    ("break", False): (
        "The left gives way first. You hear it go — a change in the "
        "noise, shouting with no orders in it. Then the men in front of "
        "you are turning, and there is no line any more, only the "
        "running. Someone has your bridle. \"Away, lord. It is done "
        "here.\"",
        "It comes apart from the flank inward, quick as ice breaking "
        "underfoot. The sergeants are hitting men with spear-shafts to "
        "turn them and it does no good. The baggage boys are already "
        "cutting the traces off the cart-horses.",
    ),
    ("pursuit", True): (
        "Then the horsemen go after them, as is always done, and what "
        "follows is not battle. You see it from the won ground: small "
        "figures run, and are ridden down, and the field grows longer "
        "and redder toward the trees.",
        "The pursuit takes what the field had not. Riders come back in "
        "twos and threes with led horses and other men's helmets, not "
        "talking much.",
    ),
    ("pursuit", False): (
        "What is left of the running is worse than the fight. The road "
        "is a litter of thrown-down shields and men face-down in the "
        "ditches, and the hoofbeats behind never seem to fall further "
        "back.",
        "They ride the rout until dark. You come off the field among "
        "strangers, everyone walking fast and no one saying where.",
    ),
}

MICRO_EVENTS = {
    "knight_dead": "Ser {name} is unhorsed beside you; his destrier rolls "
                   "over him and he does not rise.",
    "levy_dead": "{name} of your own levy takes a spear under the arm and "
                 "sits down in the mud, holding it.",
    "captured": "Ser {name} is beaten down and dragged off between two of "
                "theirs — alive, you think.",
    "commander_dead": "{name} falls with the banner across him, and for a "
                      "breath the whole line falters.",
    "commander_captured": "{name} is pulled from the saddle under their "
                          "banners. The cry goes down the line like cold "
                          "water.",
    "spared": "A blade skips off the rim of {name}'s shield and past your "
              "ear; he laughs at you, white-faced, and sets his feet.",
    "last_seen": "You see {name} last with his back to a cart, laying "
                 "about him.",
}

OUTCOME_CODAS = {
    ("unscathed", True): "You come out of it whole. Someone else's blood "
                         "has dried on your sleeve and will not brush off.",
    ("unscathed", False): "You come off the field whole, which by the "
                          "look of the road is more than most were given.",
    ("minor", True): "You finish the day on your feet with a cut above "
                     "the elbow, taken you cannot say when. The leech "
                     "sews it by firelight and calls you fortunate.",
    ("minor", False): "You carry a gash out of the press and the taste "
                      "of iron. It will close. Other things will not.",
    ("grave", True): "Somewhere in the press your shield dropped half a "
                     "hand too low. They carry the day; you are carried "
                     "off it, and the leech does not like the wound.",
    ("grave", False): "The wound is deep and badly placed, and the "
                      "retreat does it no favors. Cold mornings will "
                      "find it ever after.",
    ("captured", False): "A horse comes down across yours and the field "
                         "lands on you. When the weight is lifted, men "
                         "in their colors stand over you, and one is "
                         "already working the ring from your finger. "
                         "There will be a ransom asked.",
    ("dead", False): "The line closes where you fell. What happens after "
                     "belongs to other men.",
}

NO_STAND_LINES = (
    "Dawn comes and the enemy do not stand. Their fires are dead and "
    "their camp is stakes and litter; the scouts find only the road, "
    "used hard, going away. The men jeer to hide what they feel, which "
    "is mostly their breakfast coming back.",
    "The two hosts look at each other across the low ground all "
    "morning, and then their banners go back over the hill. No horns, "
    "no field. War is mostly this, the old men say: walking, and "
    "waiting, and the enemy declining to be where he was.",
)

TOO_LATE_LINES = (
    "You come up the road into the smell of it before you see it — "
    "smoke, and opened earth, and horses. The field was fought without "
    "you. Men who were there tell it three different ways before dusk.",
    "The banners you rode to stand under are already moving camp when "
    "you find them. The field is a day old; the crows found it first.",
)

DYING_LINES = (
    "Tell my mother it was quick. It was not, but tell her.",
    "The ground is cold under me, lord. That is all it is now — cold.",
    "Did we hold? Someone said we held. Say it again, slower.",
    "There is a girl in the mill village. Nothing was promised. But if "
    "someone would tell her, all the same.",
)


def _pick(seq, key):
    return seq[int(we.h01(key) * len(seq)) % len(seq)]


# ---------------------------------------------------------------------------
# The field as a place — a dressed open-air structure at the goal county
# (the travel-camp mint-and-enter pattern). Parented under the county so
# presence walks (LOCATED_IN -> CONTAINS^ -> County) hold while standing
# on it. Only the player's war ever materializes one.
# ---------------------------------------------------------------------------

def _is_cramped(ltype, name, blob):
    if str(ltype or "") in _CRAMPED_TYPES: return True
    b = blob if isinstance(blob, dict) else {}
    if any(b.get(k) for k in ("war_field", "camp", "toll", "point_scene")): return True
    bk = str(b.get("kind") or b.get("charter_subcategory") or "")
    try:
        from db import open_country as _oc
        if (_oc.KINDS.get(bk) or {}).get("mode", "scene") != "scene": return True
    except Exception: pass
    w = set(re.findall(r"[a-z]+", f"{ltype or ''} {name or ''} {bk}".lower()))
    return bool((w | {x[:-1] for x in w if len(x) > 3 and x.endswith("s")} | {x[:-2] for x in w if len(x) > 4 and x.endswith("es")}) & CRAMPED_EXCLUSIONS)

def _terrain_of(ltype, name, blob, pt=""):
    low = f"{ltype or ''} {pt or ''} {name or ''} {(blob if isinstance(blob, dict) else {}).get('elevation_type') or ''}".lower()
    for t, ks in (("riverbank", ("river", "crossing", "ford", "bridge")), ("hills", ("hill", "foothill", "highland", "mountain", "downs", "cliff")),
                  ("mud", ("wetland", "marsh", "bog", "fen")), ("heath", ("scrub", "heath", "moor", "coast")),
                  ("forest", ("forest", "wood")), ("sand", ("sand", "beach"))):
        if any(k in low for k in ks): return t
    return "meadow"

def select_battleground(conn, war, *, is_siege=False, county_id=None):
    """Deterministically route a war battle to an open-ground POI or besieged settlement/fort."""
    if not war or conn is None: return None
    pjson = lambda raw: raw if isinstance(raw, dict) else (we._det(raw) if raw else {})
    mk = lambda lid, ln, kind, tier, cid, sg_f, terr: {
        "loc_id": str(lid), "name": we._strip(ln or lid), "kind": kind,
        "tier": tier, "county_id": str(cid or ""), "is_siege": bool(sg_f), "terrain": terr}
    det = we._det(war.get("detail"))
    sg = det.get("siege") or {}
    if is_siege or (sg.get("invest_day") and not sg.get("fallen_day")):
        tloc = sg.get("town_loc") if sg.get("stage") == "town" and sg.get("town_loc") else sg.get("target_loc")
        if not tloc and (sg.get("target_title") or war.get("goal_title")):
            tloc = we._county_fort(conn, sg.get("target_title") or war.get("goal_title"))
        row = we._one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.blob", {"id": tloc}) if tloc else None
        if row and row[2] == "County":
            crows = we._rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(l:LocationNode) "
                             "WHERE l.type IN ['Fortification', 'Settlement', 'Village'] RETURN l.id, l.name, l.type, l.blob ORDER BY l.id", {"c": row[0]})
            row = min(crows, key=lambda r: ({"Fortification": 0, "Settlement": 1, "Village": 2}.get(r[2], 9), r[0])) if crows else None
        if row and row[2] in ("Fortification", "Settlement", "Village"):
            lid, ln, lt, lb = row[0], row[1], row[2], pjson(row[3])
            return mk(lid, ln, "siege_fort" if lt == "Fortification" else "siege_settlement",
                      "settlement", county_id or we._county_of(conn, lid), True, _terrain_of(lt, ln, lb))
        return None
    cid = county_id
    if not cid:
        try:
            hosts = we._hosts_of(conn, war["id"]) if war.get("id") else {}
            ha, hd = hosts.get("attacker"), hosts.get("defender")
            if ha and hd and ha.get("state") != "disbanded" and hd.get("state") != "disbanded":
                today = _today(conn)
                cid = next((ca for d in (today, next_campaign_day(war["id"], today))
                            if (ca := we.host_county_on(conn, ha, d)) and ca == we.host_county_on(conn, hd, d)), None)
                if not cid:
                    from db import host_orders
                    oa = host_orders.effective_order(ha, today)
                    if oa.get("kind") == "advance" and oa.get("target_loc"): cid = we._county_of(conn, oa["target_loc"])
        except Exception: pass
        cid = cid or _goal_county(conn, war)
    if not cid: return None
    try:
        from db import sites as _sites
        hidden = set(_sites.hidden_ids(conn) or ())
    except Exception: hidden = set()
    one_hop = we._rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(l:LocationNode) RETURN l.id, l.name, l.type, l.blob ORDER BY l.id", {"c": cid})
    two_hop = we._rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(p:LocationNode)-[:CONTAINS]->(s:LocationNode) "
                       "WHERE s.type = 'Structure' RETURN p.id, p.type, s.id, s.name, s.blob ORDER BY p.id, s.id", {"c": cid})
    tolled_x = {p_id for p_id, pt, s_id, _sn, sb in two_hop if pt == "Crossing" and s_id not in hidden and not pjson(sb).get("point_scene")}
    open_cands, by_t = [], {"Village": [], "Fortification": [], "Settlement": []}
    def _rank_open(lid, ln, lt, lb, pt=""):
        low = f"{ln or ''} {lb.get('kind') or ''} {lb.get('charter_subcategory') or ''}".lower()
        if "battlefield" in low: open_cands.append((0, lid, ln, "ancient_battlefield", _terrain_of("Landmark", ln, lb, pt)))
        elif lt == "Crossing" or any(t in low for t in ("crossing", "ford", "bridge")):
            open_cands.append((1, lid, ln, "crossing", _terrain_of("Crossing", ln, lb, pt)))
        elif any(t in low for t in _OPEN_POI_TERMS):
            open_cands.append((2, lid, ln, "open_landmark", _terrain_of("Landmark", ln, lb, pt)))
    for _pid, pt, s_id, sn, sb_raw in two_hop:
        if pt not in ("Fortification", "Settlement", "Village", "Crossing") and s_id not in hidden and not str(s_id).startswith(("loc_war_field_", "loc_travel_camp")):
            sb = pjson(sb_raw)
            if not _is_cramped("Structure", sn, sb): _rank_open(s_id, sn, "Structure", sb, pt)
    for lid, ln, lt, lb_raw in one_hop:
        if lid in hidden or str(lid).startswith(("loc_war_field_", "loc_travel_camp")): continue
        lb = pjson(lb_raw)
        if lt == "Crossing" and lid not in tolled_x and not _is_cramped(lt, ln, lb): _rank_open(lid, ln, lt, lb)
        elif lt == "Structure" and not _is_cramped(lt, ln, lb): _rank_open(lid, ln, lt, lb)
        elif lt in by_t: by_t[lt].append((lid, ln, lt, lb))
    if open_cands:
        _rk, lid, ln, kind, terr = min(open_cands, key=lambda x: (x[0], x[1]))
        return mk(lid, ln, kind, "interior", cid, False, terr)
    for lt, kind in (("Village", "village_outskirts"), ("Fortification", "fort_outskirts"), ("Settlement", "town_outskirts")):
        if by_t[lt]:
            lid, ln, ltype, lb = by_t[lt][0]
            return mk(lid, ln, kind, "settlement", cid, False, _terrain_of(ltype, ln, lb))
    return None

def _with_bg(out, conn, war, sess=None):
    try:
        bg = (sess or {}).get("battleground") or (select_battleground(conn, war) if war else None)
        if bg: out["battleground"] = bg
    except Exception: pass
    return out


def field_struct_id(war_id):
    return f"loc_war_field_{war_id}"


def ensure_field(conn, war):
    """Mint the field once: one big open-air room, your ranks marked by
    watch posts, the camp at your back, the enemy beyond the north edge
    (client dressing). Idempotent."""
    import math as _math
    import uuid as _uuid
    sid = field_struct_id(war["id"])
    try:
        bg = select_battleground(conn, war)
    except Exception:
        bg = None
    sblob_data = {"war_field": True, "war_id": war["id"], "enemy_mass": True}
    if bg:
        sblob_data["battleground"] = bg
    if we._one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id",
               {"id": sid}):
        # A field minted for an EARLIER day may still wear that day's
        # aftermath (mounds, no enemy) — a fresh dawn re-arms the dress.
        # The playtest caught a probe field rendering yesterday's grief.
        try:
            conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                         {"id": sid, "b": json.dumps(sblob_data)})
            rid0 = f"{sid}_ground"
            rrow = we._one(conn, "MATCH (r:LocationNode {id: $id}) "
                                 "RETURN r.blob", {"id": rid0})
            if rrow:
                try:
                    rblob = json.loads(rrow[0] or "{}")
                except Exception:
                    rblob = {}
                style = rblob.get("style") or {}
                style["dawn"] = True
                style.pop("aftermath", None)
                rblob["style"] = style
                conn.execute("MATCH (r:LocationNode {id: $id}) "
                             "SET r.blob = $b",
                             {"id": rid0, "b": json.dumps(rblob)})
        except Exception as exc:
            print(f"[field] dawn re-arm skipped: {exc}")
        return sid
    det = we._det(war["detail"])
    title = _field_title(det)
    pcounty = _player_county(conn)
    county = pcounty if (pcounty and pcounty in _front_counties(conn, war)) \
        else _goal_county(conn, war)
    cx, cy = 50.0, 50.0
    w, h = 44.0, 26.0
    poly = [[cx - w / 2, cy - h / 2], [cx + w / 2, cy - h / 2],
            [cx + w / 2, cy + h / 2], [cx - w / 2, cy + h / 2],
            [cx - w / 2, cy - h / 2]]
    conn.execute(
        "CREATE (s:LocationNode {id: $id, name: $n, type: 'Structure', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $cx, local_y: $cy, "
        "width: $w, height: $h, z_level: 0, polygon: '[]', blob: $blob, footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": sid, "n": title, "cx": cx, "cy": cy, "w": w, "h": h,
         "blob": json.dumps(sblob_data)})
    rid = f"{sid}_ground"
    conn.execute(
        "CREATE (r:LocationNode {id: $id, name: $n, type: 'Room', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $cx, local_y: $cy, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: $poly, blob: $blob, footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": rid, "n": "The Trampled Ground", "cx": cx, "cy": cy,
         "poly": json.dumps([poly]),
         "blob": json.dumps({
             "style": {"kind": "courtyard", "floor": "dirt",
                       "wall": "stone", "dawn": True, "war_field": True},
             "room_role": "war_field", "privacy": 0})})
    conn.execute("MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r})"
                 " CREATE (s)-[:CONTAINS]->(r)", {"s": sid, "r": rid})
    if county:
        conn.execute("MATCH (c:LocationNode {id: $c}), "
                     "(s:LocationNode {id: $s}) "
                     "CREATE (c)-[:CONTAINS]->(s)", {"c": county, "s": sid})

    def asset(name, ax, ay, yaw=None):
        aid = f"loc_{_uuid.uuid4()}"
        conn.execute(
            "CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', "
            "x: 0.0, y: 0.0, elevation: 0.0, local_x: $ax, local_y: $ay, "
            "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
            "blob: $blob, footprint: '', visual_buildings: '', visual_roads: ''})",
            {"id": aid, "n": name, "ax": ax, "ay": ay,
             "blob": json.dumps({"yaw": (yaw if yaw is not None else
                                         _math.atan2(0.0, -1.0))})})
        conn.execute("MATCH (r:LocationNode {id: $r}), "
                     "(a:LocationNode {id: $a}) "
                     "CREATE (r)-[:CONTAINS]->(a)", {"r": rid, "a": aid})

    # Two ranks facing the north edge (the enemy side, yaw 0), the camp
    # at your back.
    for i in range(8):
        asset("Watch Post", cx - 14.0 + i * 4.0, cy - 5.0, yaw=0.0)
    for i in range(7):
        asset("Watch Post", cx - 12.0 + i * 4.0, cy - 2.0, yaw=0.0)
    asset("Campfire", cx, cy + 8.0)
    asset("Tent", cx - 8.0, cy + 9.0)
    asset("Tent", cx + 8.5, cy + 8.5)
    asset("Cart", cx + 14.0, cy + 10.0)
    asset("Log Bench", cx - 2.5, cy + 6.5)
    print(f"[field] {title} materialized")
    return sid


def _field_room_id(war_id):
    return f"{field_struct_id(war_id)}_ground"


def _place_cast(conn, war, sess):
    """Stand the named men of the player's side on the field (their true
    rooms stashed for the unstash at day's end). The player walks in by
    his own feet — never placed, never pinned."""
    det = we._det(war["detail"])
    side = _player_side(conn, war, det) or "attacker"
    host = we._hosts_of(conn, war["id"]).get(side) or {}
    cast = []
    try:
        cast = ([host.get("commander_cid")] if host.get("commander_cid")
                else [])
        cast += json.loads(host.get("knights") or "[]")
        cast += json.loads(host.get("levy") or "[]")[:8]
    except Exception:
        pass
    rid = _field_room_id(war["id"])
    stash = {}
    for cid in [c for c in dict.fromkeys(cast) if c]:
        row = we._one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                            "(l:LocationNode) RETURN l.id", {"c": cid})
        stash[cid] = row[0] if row else ""
        try:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->"
                         "(:LocationNode) DELETE r", {"c": cid})
            conn.execute("MATCH (c:Character {id: $c}), "
                         "(l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)",
                         {"c": cid, "l": rid})
        except Exception:
            pass
    sess["stash"] = stash


def _unstash_cast(conn, sess):
    for cid, room in (sess.get("stash") or {}).items():
        try:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->"
                         "(:LocationNode) DELETE r", {"c": cid})
            if room:
                conn.execute("MATCH (c:Character {id: $c}), "
                             "(l:LocationNode {id: $l}) "
                             "CREATE (c)-[:LOCATED_IN]->(l)",
                             {"c": cid, "l": room})
        except Exception:
            pass
    sess["stash"] = {}
    _step_player_off_field(conn, sess)


def _stand_player_on_field(conn, war, sess):
    """He walks from the camp onto the line — LOCATED_IN the field ground,
    so the client renders it as a LIVE scene (ranks, enemy mass), not a
    spyglass view. Same county as the fort he rode to, so presence holds.
    His prior room is kept for the step back at day's end. The player is
    never PINNED (live_overrides never touches him) — this is only where
    he stands."""
    pid, _t = we._player_and_titles(conn)
    if not pid:
        return
    rid = _field_room_id(war["id"])
    row = we._one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                        "(l:LocationNode) RETURN l.id", {"c": pid})
    sess["player_home"] = row[0] if row else ""
    try:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->"
                     "(:LocationNode) DELETE r", {"c": pid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l})"
                     " CREATE (c)-[:LOCATED_IN]->(l)", {"c": pid, "l": rid})
    except Exception:
        pass


def _step_player_off_field(conn, sess):
    """Off the field at day's end — back to where he stood (the fort he
    rode to). Captivity/death paths re-home him themselves, so skip if he
    is no longer ours to move."""
    pid, _t = we._player_and_titles(conn)
    home = sess.get("player_home")
    if not pid or home is None:
        return
    sess["player_home"] = None
    # A captive or a corpse is elsewhere now — don't drag him back.
    if we._one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->"
                     "(:TitleNode) RETURN p LIMIT 1", {"c": pid}):
        return
    if we._one(conn, "MATCH (c:Character {id: $c}) WHERE "
                     "coalesce(c.is_dead, false) RETURN c.id", {"c": pid}):
        return
    cur = we._one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                        "(l:LocationNode) RETURN l.id", {"c": pid})
    # Only move him if he is still standing on the field (he may have
    # walked off himself).
    if not cur or not str(cur[0]).startswith("loc_war_field_"):
        return
    if not home:
        return
    try:
        # the shared headless placer: LOCATED_IN AND character_locations move
        # together (a raw edge write left /api/room stale - L2701)
        from db import heir_travel
        heir_travel.place_player_headless(conn, pid, home, reason="off the field")
    except Exception as exc:
        print(f"[war] off the field: placement skipped: {exc}")


def _dress_aftermath(conn, war_id):
    """Flip the room's dressing: dawn is done, the field after begins."""
    rid = _field_room_id(war_id)
    row = we._one(conn, "MATCH (r:LocationNode {id: $id}) RETURN r.blob",
                  {"id": rid})
    if not row:
        return
    try:
        blob = json.loads(row[0] or "{}")
    except Exception:
        blob = {}
    style = blob.get("style") or {}
    style["dawn"] = False
    style["aftermath"] = True
    blob["style"] = style
    conn.execute("MATCH (r:LocationNode {id: $id}) SET r.blob = $b",
                 {"id": rid, "b": json.dumps(blob)})
    sid = field_struct_id(war_id)
    srow = we._one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.blob",
                   {"id": sid})
    if srow:
        try:
            sblob = json.loads(srow[0] or "{}")
        except Exception:
            sblob = {}
        sblob["enemy_mass"] = False
        sblob["aftermath"] = True
        conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b",
                     {"id": sid, "b": json.dumps(sblob)})


# ---------------------------------------------------------------------------
# Scene assembly
# ---------------------------------------------------------------------------

def _war_row(conn, war_id):
    for w in we.active_wars(conn):
        if w["id"] == war_id:
            return w
    keys = ("id", "cb", "attacker_title", "defender_title", "goal_title",
            "claimant_cid", "started_day", "status", "score", "tier",
            "holy", "detail")
    r = we._one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.id, w.cb, "
                      "w.attacker_title, w.defender_title, w.goal_title, "
                      "w.claimant_cid, w.started_day, w.status, w.score, "
                      "w.tier, w.holy, w.detail", {"id": war_id})
    return dict(zip(keys, r)) if r else None


def _field_title(det):
    return f"The field before {we._strip(det.get('goal_name', 'the walls'))}"


def _player_side_rep(conn, war, det):
    """(rep, won, side) — the committed battle report seen from the
    player's side of it."""
    rep = det.get("battle") or {}
    side = _player_side(conn, war, det) or "attacker"
    step = int(rep.get("step") or 0)
    won = (step > 0) if side == "attacker" else (step < 0)
    return rep, won, side


def _side_fates(rep, side):
    return [f for f in (rep.get("fates") or []) if f[3] == side]


def _micro_for(fate_row):
    cid, name, kind, side, fate = fate_row
    if kind == "commander":
        key = "commander_dead" if fate == "dead" else (
            "commander_captured" if fate == "captured" else "spared")
    elif fate == "dead":
        key = "knight_dead" if kind == "knight" else "levy_dead"
    elif fate == "captured":
        key = "captured"
    else:
        key = "spared"
    return MICRO_EVENTS[key].format(name=name or "a man you know")


def _chips(*pairs):
    return [{"id": i, "label": l} for i, l in pairs if i]


def front_state(conn):
    """The YOUR PART 'front' block — read-side arithmetic only, zero war
    writes. Announces a coming meet (hedged: banners drift, and the enemy
    may decline to stand) and hands the client the goal fort to feed the
    ORDINARY travel planner. Suppressed once he stands at the front."""
    today = _today(conn)
    for war in _serving_wars(conn):
        det = we._det(war["detail"])
        hosts = we._hosts_of(conn, war["id"])
        ha, hd = hosts.get("attacker"), hosts.get("defender")
        if not ha or not hd or ha["state"] == "disbanded" \
                or hd["state"] == "disbanded":
            continue
        goal = we._strip(det.get("goal_name", "the border"))
        if player_at_front(conn, war):
            return _with_bg({"war_id": war["id"], "at_front": True,
                             "line": f"You stand with the host before {goal}.",
                             "target_id": None}, conn, war)
        ds = next_campaign_day(war["id"], today)
        if ds - today > RIDE_ANNOUNCE_LEAD_DAYS:
            continue
        try:
            mode = we.week_mode(conn, war, ha, hd, ds)
            if not mode:
                continue   # no contact, no field: no ride for nothing
            peek = we.week_report(conn, war, ha, hd, ds, mode)
            if abs(int(peek.get("step") or 0)) < we.BATTLE_STEP_MIN:
                continue   # the week reads quiet — no ride for nothing
        except Exception:
            continue
        days = ds - today
        when = ("at first light" if days <= 1 else
                "within days" if days <= 3 else "within the week")
        try:
            sg = det.get("siege") or {}
            fort = (sg.get("target_loc")
                    if sg.get("invest_day") and not sg.get("fallen_day")
                    else None)
            if not fort:
                from db import host_orders
                oa = host_orders.effective_order(ha, ds)
                if oa.get("kind") == "advance" and oa.get("target_loc"):
                    fort = oa["target_loc"]
            if not fort:
                fort = we._county_fort(conn, war["goal_title"])
        except Exception:
            fort = None
        return _with_bg({"war_id": war["id"], "at_front": False,
                         "line": f"The marshal reckons the hosts will meet {when}, "
                                 f"near {goal}.",
                         "target_id": fort}, conn, war)
    return None


# ---------------------------------------------------------------------------
# describe() — the GET payload. Pure read; the session is only ever
# created by an act (a POST).
# ---------------------------------------------------------------------------

def describe(conn):
    sess = _session(conn)
    today = _today(conn)

    # A live (or just-finished-today) session speaks for itself.
    if sess and int(sess.get("day") or 0) == today and not sess.get("done"):
        war = _war_row(conn, sess["war_id"])
        det = we._det(war["detail"]) if war else {}
        return _with_bg({"live": True, "phase": sess["phase"],
                         "war_id": sess["war_id"], "title": _field_title(det),
                         "banner_line": _bar_line(sess["phase"]),
                         "chip": _bar_chip(sess["phase"]),
                         "building_id": sess.get("building_id") or None}, conn, war, sess)

    # No session. TWO passes over the serving wars: a war whose day is
    # LIVE (armed dawn, or fought-today) always outranks another war's
    # standing eve — the playtest found a leftover eve masking a fresh
    # dawn because the first-serving war answered for all of them.
    serving = _serving_wars(conn)
    for war in serving:
        det = we._det(war["detail"])
        bp = det.get("battle_pending") or {}
        if int(bp.get("day") or 0) == today:
            sid = field_struct_id(war["id"])
            has = we._one(conn, "MATCH (l:LocationNode {id: $id}) "
                                "RETURN l.id", {"id": sid})
            return _with_bg({"live": True, "phase": "dawn", "war_id": war["id"],
                             "title": _field_title(det),
                             "banner_line": "The line is forming. The day will "
                                            "not wait long.",
                             "chip": {"id": "take_your_place",
                                      "label": "Take your place in the line"},
                             "building_id": sid if has else None}, conn, war)
    for war in serving:
        det = we._det(war["detail"])
        # Fought today without him — inline resolution landed already.
        # NEVER for a day he PLAYED: a done session for this war today
        # means he stood in it (the live spec caught the strip offering
        # "before you reached it" to the man riding home from it).
        if sess and sess.get("war_id") == war["id"] \
                and int(sess.get("day") or 0) == today:
            continue
        if int(det.get("last_campaign_day") or 0) == today \
                and player_at_front(conn, war) \
                and (det.get("battle") or {}).get("battle"):
            return _with_bg({"live": True, "phase": "too_late", "war_id": war["id"],
                             "title": _field_title(det),
                             "banner_line": "The field was fought before you "
                                            "reached it.",
                             "chip": {"id": "walk_late_field",
                                      "label": "See what is left of it"}}, conn, war)
    for war in serving:
        det = we._det(war["detail"])
        # At the front before the day: the eve. The shriving line is open
        # (M10 surfaces the M6 petition where the player actually stands).
        if player_at_front(conn, war):
            ds = next_campaign_day(war["id"], today)
            when = "at first light" if ds == today + 1 else "within days"
            st = we._load_state(conn)
            shriven = bool((st.get("field_prep") or {}).get("shriven"))
            out = {"live": True, "phase": "eve", "war_id": war["id"],
                   "title": _field_title(det),
                   "banner_line": f"The hosts stand within sight of one "
                                  f"another. Men speak of a field "
                                  f"{when}.",
                   "chip": (None if shriven else
                            {"id": "be_shriven",
                             "label": _rite_words(conn)["chip"]})}
            if _orders_war(conn) is not None:
                out["orders_chip"] = ORDERS_CHIP
            return _with_bg(out, conn, war)
    # Realm Statecraft 1.4: the lord stands where his own host is camped (or
    # marching) — the war strip offers him the orders, given by word of mouth.
    ow = _orders_war(conn)
    if ow is not None:
        det = we._det(ow["detail"])
        return _with_bg({"live": True, "phase": "camp", "war_id": ow["id"],
                         "title": _field_title(det),
                         "banner_line": "Your host is about you; the captains wait "
                                        "on your word.",
                         "chip": ORDERS_CHIP}, conn, ow)
    return {"live": False, "phase": "none", "war_id": "",
            "title": "", "banner_line": "", "chip": None,
            "reason": "no field stands before you"}


def _bar_line(phase):
    return {
        "dawn": "The line is forming. The day will not wait long.",
        "oration": "The commander sits his horse before the line.",
        "station": "The sergeants are calling men to their places.",
        "clash1": "The horns. The line moves.",
        "clash2": "The field is joined.",
        "clash3": "The day is turning, one way or the other.",
        "resolve": "The field is deciding what it cost you.",
        "aftermath": "The field is yours to walk.",
    }.get(phase, "")


def _bar_chip(phase):
    return {
        "dawn": {"id": "take_your_place",
                 "label": "Take your place in the line"},
        "oration": {"id": "resume", "label": "Return to the line"},
        "station": {"id": "resume", "label": "Return to the line"},
        "clash1": {"id": "resume", "label": "Back into the press"},
        "clash2": {"id": "resume", "label": "Back into the press"},
        "clash3": {"id": "resume", "label": "Back into the press"},
        "resolve": {"id": "resume", "label": "See the day out"},
        "aftermath": {"id": "resume", "label": "Walk the field"},
    }.get(phase)


# ---------------------------------------------------------------------------
# act() — the POST state machine. Monotonic phases; a stale or unknown
# action returns a canned deflection, never an error; every accepted act
# is one session save (single-statement SET) plus its recorded facts.
# ---------------------------------------------------------------------------

def _deflect(reason):
    return {"ok": False, "reason": reason,
            "line": "The moment has moved on; the field does not wait "
                    "on second thoughts."}


ORDERS_CHIP = {"id": "host_orders", "label": "Give orders to the host"}


def _orders_war(conn):
    """The lord's own raging war whose mustered host stands in the county
    under his feet (host_orders presence: journey-aware), or None. HTTP-side
    only — the ledger never asks this."""
    try:
        from db import host_orders
        pid, _t = we._player_and_titles(conn)
        if not pid:
            return None
        rows = host_orders._positioned_rows()
        lc = host_orders.lord_county(conn, pid, rows)
        if not lc:
            return None
        for w in we.active_wars(conn):
            if w.get("status") != "raging":
                continue
            side = we._player_belligerent(conn, w)
            host = we._hosts_of(conn, w["id"]).get(side) if side else None
            if not host or host["state"] == "disbanded":
                continue
            if host_orders.host_county_live(conn, host, rows) == lc:
                return w
    except Exception as exc:
        print(f"[field] orders presence skipped: {exc}")
    return None


def _orders_scene(conn, war, line=None):
    """The order verbs at the host's side — each one immediate."""
    from db import host_orders
    side = we._player_belligerent(conn, war)
    host = we._hosts_of(conn, war["id"]).get(side)
    today = _today(conn)
    order = host_orders.effective_order(host, today)
    narr = [line] if line else []
    narr.append(host_orders.order_sentence(conn, war, host, order))
    chips = []
    for k in host_orders.allowed_kinds(war, side):
        if k == "advance":
            for t in host_orders.valid_targets(conn, war)[:6]:
                chips.append({"id": f"order:advance:{t['loc_id']}",
                              "label": f"Advance on {t['name']}"})
        else:
            chips.append({"id": f"order:{k}",
                          "label": host_orders.KIND_LABELS[k]})
    if order.get("stance") == "avoid":
        chips.append({"id": "order:stance:seek", "label": "Seek battle"})
    else:
        chips.append({"id": "order:stance:avoid", "label": "Avoid battle"})
    chips.append({"id": "orders_done", "label": "Enough"})
    return _scene("orders", "Orders to the host", narr, chips)


def _act_orders(conn, action):
    from db import host_orders
    war = _orders_war(conn)
    if war is None:
        return _deflect("your host is not about you")
    if action == "host_orders":
        return {"ok": True, "scene": _orders_scene(conn, war)}
    if action == "orders_done":
        return {"ok": True, "scene": _scene("orders", "Orders to the host",
                                            ["The captains go to their men."],
                                            [], done=True)}
    parts = action.split(":", 2)
    kind = parts[1] if len(parts) > 1 else ""
    if kind == "stance":
        side = we._player_belligerent(conn, war)
        host = we._hosts_of(conn, war["id"]).get(side)
        cur = host_orders.effective_order(host, _today(conn))
        r = host_orders.issue(conn, war["id"], cur.get("kind") or "hold",
                              target_loc=cur.get("target_loc") or None,
                              stance=parts[2] if len(parts) > 2 else "seek",
                              force_immediate=True)
    else:
        r = host_orders.issue(conn, war["id"], kind,
                              target_loc=(parts[2] if len(parts) > 2 else None),
                              force_immediate=True)
    if not r.get("ok"):
        return _deflect(r.get("reason") or "the captains look at one another")
    return {"ok": True,
            "scene": _orders_scene(conn, war, (r.get("lines") or [""])[0])}


def act(conn, action, words=None):
    if action in ("host_orders", "orders_done") or \
            str(action).startswith("order:"):
        return _act_orders(conn, action)
    st = we._load_state(conn)
    sess = st.get("field") or None
    today = _today(conn)

    if action == "take_your_place":
        return _act_open(conn, st, sess, today)
    if action == "walk_late_field":
        return _act_too_late(conn, today)
    if action == "be_shriven":
        return _act_be_shriven(conn, today)
    if not sess or sess.get("done") or int(sess.get("day") or 0) != today:
        return _deflect("no live field scene")
    if action == "resume":
        return {"ok": True, "scene": _scene_for(conn, sess)}

    phase = sess.get("phase")
    handlers = {
        "oration": {"add_words": _act_add_words,
                    "keep_silence": _act_keep_silence},
        "station": {"station_line": _act_station,
                    "station_reserve": _act_station,
                    "station_rear": _act_station},
        "clash1": {"steady_the_line": _act_flavor_1,
                   "onward_1": _act_advance},
        "clash2": {"stand_over": _act_save,
                   "onward_2": _act_advance},
        "clash3": {"ride_them_down": _act_flavor_3,
                   "let_them_run": _act_flavor_3,
                   "run": _act_flee,
                   "stand_rearguard": _act_flavor_3,
                   "onward_3": _act_advance},
        "resolve": {"walk_the_field": _act_aftermath},
        "aftermath": {"kneel_beside": _act_kneel,
                      "ride_for_home": _act_finish},
    }
    fn = (handlers.get(phase) or {}).get(action)
    if not fn:
        return _deflect(f"'{action}' is not before you now")
    return fn(conn, st, sess, action, words)


def _scene(phase, title, narration, chips, speech=None, micro=None,
           input_=None, done=False, llm=None, reenter=False):
    out = {"phase": phase, "title": title,
           "narration": narration if isinstance(narration, list)
           else [narration],
           "chips": chips, "done": done}
    if speech:
        out["speech"] = speech
    if micro:
        out["micro"] = micro
    if input_:
        out["input"] = input_
    if llm:
        out["llm"] = llm   # main.py performs and replaces; never client-bound
    if reenter:
        out["reenter"] = True
    return out


def _act_open(conn, st, sess, today):
    """take_your_place — the one act that CREATES the session. Records the
    `present` fact (morale) and shows the dawn line + the commander."""
    if sess and int(sess.get("day") or 0) == today and not sess.get("done"):
        return {"ok": True, "scene": _scene_for(conn, sess)}
    armed = None
    for war in _serving_wars(conn):
        det = we._det(war["detail"])
        bp = det.get("battle_pending") or {}
        if int(bp.get("day") or 0) == today:
            armed = (war, det)
            break
    if not armed:
        return _deflect("no line is forming today")
    war, det = armed
    det["present"] = {"day": today}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war["id"], "d": json.dumps(det)})
    prep = st.pop("field_prep", None) or {}
    pid_open, _t_open = we._player_and_titles(conn)
    sess = {"war_id": war["id"], "day": today, "phase": "oration",
            "station": "", "words": "", "shriven":
                bool(prep.get("shriven")), "downed": None,
            "downed_result": "", "holds": [], "fled": False,
            "destrier": lord_destrier(conn, pid_open, today),
            "outcome": None, "consequences_done": False, "done": False}
    try:
        sess["battleground"] = select_battleground(conn, war)
        sess["building_id"] = ensure_field(conn, war)
        _place_cast(conn, war, sess)
        _stand_player_on_field(conn, war, sess)
    except Exception as exc:
        print(f"[field] field place skipped: {exc}")
    _save_session(conn, sess, state=st)
    _journal(conn, "You took your place in the line at "
             + we._strip(det.get("goal_name", "the field")) + ".",
             f"field_place_{war['id']}_{today}")
    cmd_name = _commander_name(conn, war, det)
    oration = _pick(ORATIONS, f"oration_pick|{war['id']}|{today}")
    return {"ok": True, "scene": _scene(
        "oration", _field_title(det),
        [_pick(DAWN_OPENERS, f"dawn|{war['id']}|{today}"),
         f"{cmd_name} walks his horse out before the line and turns it "
         f"to face the men."],
        _chips(("add_words", "Add your voice"),
               ("keep_silence", "Keep your silence")),
        speech=[{"name": cmd_name, "text": oration}],
        input_={"placeholder": "Add your word to the line…"},
        llm={"kind": "oration", "war_id": war["id"]})}


def _commander_name(conn, war, det):
    side = _player_side(conn, war, det) or "attacker"
    hosts = we._hosts_of(conn, war["id"])
    host = hosts.get(side) or {}
    hdet = we._det(host.get("detail"))
    return hdet.get("commander_name") or "The commander"


def _act_add_words(conn, st, sess, action, words):
    """The player speaks to the line — the ORATION roll, his traits, his
    gamble. The band is the recorded fact the phases will read."""
    war = _war_row(conn, sess["war_id"])
    det = we._det(war["detail"])
    pid, _t = we._player_and_titles(conn)
    roll = 1 + int(we.h01(
        f"field_oration|{war['id']}|{sess['day']}|{pid}") * 100)
    mod = 0
    row = we._one(conn, "MATCH (c:Character {id: $c}) RETURN "
                        "c.visible_traits, c.hidden_traits, "
                        "c.physical_traits", {"c": pid}) if pid else None
    if row:
        tokens = {t.strip().lower()
                  for t in (row[0] or []) + (row[1] or []) + (row[2] or [])}
        for name, m in ORATION_TRAIT_MODS:
            if name in tokens:
                mod += m
    if pid:
        try: from db import skills as _sk; mod += max(-12, min(12, (int(_sk.skill_of(conn, pid, "diplomacy")) - 8) * 2))
        except Exception: pass
    total = roll + mod
    margin = total - ORATION_DC
    if margin >= 10:
        band = "success"
    elif margin >= 0:
        band = "partial_success"
    elif margin > -20:
        band = "partial_failure"
    else:
        band = "full_failure"
    det["oration"] = {"day": sess["day"], "band": band}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war["id"], "d": json.dumps(det)})
    sess["words"] = (words or "")[:200]
    sess["phase"] = "station"
    _save_session(conn, sess, state=st)
    return {"ok": True, "scene": _scene(
        "station", _field_title(det),
        [ORATION_RECEPTION[band],
         "The sergeants are calling men to their places. Where a count "
         "stands is his own to choose — and the men will see it."],
        _station_chips(),
        llm={"kind": "oration_answer", "war_id": war["id"],
             "words": sess["words"], "band": band})}


def _act_keep_silence(conn, st, sess, action, words):
    war = _war_row(conn, sess["war_id"])
    det = we._det(war["detail"])
    sess["phase"] = "station"
    _save_session(conn, sess, state=st)
    return {"ok": True, "scene": _scene(
        "station", _field_title(det),
        ["You let the commander's words stand alone. The line settles "
         "its shields.",
         "The sergeants are calling men to their places. Where a count "
         "stands is his own to choose — and the men will see it."],
        _station_chips())}


def _station_chips():
    return [
        {"id": "station_line", "label": "Fight in the line",
         "note": "steadies the men's heart (morale boost) — real risk of death if the line breaks"},
        {"id": "station_reserve", "label": "Hold with the reserve",
         "note": "committed where the day turns — steady morale, safe from front-line death"},
        {"id": "station_rear", "label": "Keep to the rear",
         "note": "spares your life (capture at worst) — saps the men's heart (morale drag)"},
    ]


def _act_station(conn, st, sess, action, words):
    """The station is chosen — and the horns go. THIS is the charge: the
    armed battle resolves NOW, with today's keys, after every recorded
    fact (oration, presence, blessing) is already on the ledger."""
    sess["station"] = {"station_line": "line", "station_reserve": "reserve",
                       "station_rear": "hang_back"}[action]
    war = _war_row(conn, sess["war_id"])
    if not war:
        return _deflect("the war has ended under you")
    det0 = we._det(war["detail"])
    det0["station"] = {"day": sess["day"], "place": sess["station"]}
    if "destrier" not in sess:
        sess["destrier"] = lord_destrier(conn, None, sess["day"])
    d_bonus = destrier_charge_bonus(bool(sess.get("destrier")), sess["station"])
    if d_bonus > 0:
        det0["destrier"] = {"day": sess["day"], "name": sess["destrier"]["name"], "bonus": d_bonus}
    raw_det0 = json.dumps(det0)
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war["id"], "d": raw_det0})
    war = dict(war, detail=raw_det0)
    rep = we.resolve_armed_battle(conn, war, [])
    war = _war_row(conn, sess["war_id"]) or war
    det = we._det(war["detail"])
    if rep is None:
        rep = det.get("battle") or {}
    if not rep or not rep.get("battle"):
        # The enemy did not stand — the armed week resolved under the
        # gate. One compressed card; the ledger looks like any quiet week.
        # The lines break camp: the cast go home NOW (a stranded cast
        # skews the next muster's picks — the probe caught it).
        sess["phase"] = "done"
        sess["done"] = True
        sess["outcome"] = {"band": "no_stand"}
        _unstash_cast(conn, sess)
        _save_session(conn, sess, state=st)
        _journal(conn, "The enemy did not stand at "
                 + we._strip(det.get("goal_name", "the field")) + ".",
                 f"field_nostand_{war['id']}_{sess['day']}")
        return {"ok": True, "scene": _scene(
            "done", _field_title(det),
            [_pick(NO_STAND_LINES, f"nostand|{war['id']}|{sess['day']}")],
            _chips(("close", "Back to the camp")), done=True)}
    # A field. Pick the downed soul (the save chip's man) and hold him.
    downed = _pick_downed(conn, war, rep, det)
    if downed:
        sess["downed"] = downed
        sess["downed_result"] = "pending"
        sess["holds"] = [downed["cid"]] if downed["fate"] == "dead" else []
    sess["phase"] = "clash1"
    _save_session(conn, sess, state=st)
    _eyewitness_pin(conn, war, sess["day"])
    _witness_commander(conn, war, det)
    return {"ok": True, "scene": _clash_scene(conn, war, det, sess, 1)}


def _pick_downed(conn, war, rep, det):
    """One fated fall of the player's side surfaced as saveable — keyed,
    knights first, deterministic. The original roll stays the
    no-intervention truth; only a live save can better it."""
    side = _player_side(conn, war, det) or "attacker"
    cands = [f for f in _side_fates(rep, side)
             if f[4] in ("dead", "captured")]
    if not cands:
        return None
    cands.sort(key=lambda f: (0 if f[2] in ("knight", "commander") else 1,
                              f[0]))
    r = we.h01(f"field_downed|{war['id']}|{rep.get('day')}")
    if r >= FIELD_DOWNED_CHANCE:
        return None
    row = cands[int(r / FIELD_DOWNED_CHANCE * len(cands)) % len(cands)]
    return {"cid": row[0], "name": row[1] or "a sworn man",
            "kind": row[2], "fate": row[4]}


def _clash_scene(conn, war, det, sess, n):
    rep, won, side = _player_side_rep(conn, war, det)
    phases = rep.get("phases") or []
    if len(phases) < n:
        return _scene(f"clash{n}", _field_title(det),
                      ["The field is a blur of iron and voices."],
                      _chips((f"onward_{n}", "See it through")))
    ph = phases[n - 1]
    kind = ph.get("kind") or ("charge", "press", "break")[n - 1]
    m = float(ph.get("m") or 0.0)
    d_bonus = destrier_charge_bonus(bool(sess.get("destrier")), sess.get("station") or "reserve")
    if kind == "charge" and d_bonus > 0:
        m = (m + d_bonus) if side == "attacker" else (m - d_bonus)
    phase_won = (m > 0) if side == "attacker" else (m < 0)
    text = _pick(PASSAGES[(kind, phase_won)],
                 f"passage|{war['id']}|{sess['day']}|{n}")
    narr = [text]
    if n == 1 and d_bonus > 0:
        dline = _destrier_charge_line(sess.get("destrier"))
        if dline:
            narr.append(dline)
    micro = _micro_line(sess, det, rep, side, n)
    chips = _clash_chips(sess, n, won)
    return _scene(f"clash{n}", _field_title(det), narr, chips,
                  micro=[micro] if micro else None)


def _micro_line(sess, det, rep, side, n):
    """At most one named beat per passage; the downed man owns passage 2."""
    fates = _side_fates(rep, side)
    if n == 2 and sess.get("downed"):
        d = sess["downed"]
        key = ("knight_dead" if d["kind"] in ("knight", "commander")
               else "levy_dead") if d["fate"] == "dead" else "captured"
        return MICRO_EVENTS[key].format(name=d["name"])
    pool = [f for f in fates
            if not (sess.get("downed") and f[0] == sess["downed"]["cid"])]
    if not pool:
        return None
    if n == 1:
        spared = [f for f in pool if f[4] == "spared"]
        pick = spared or pool
    else:
        fallen = [f for f in pool if f[4] != "spared"]
        pick = fallen or pool
    row = pick[int(we.h01(f"micro|{sess['war_id']}|{sess['day']}|{n}")
                   * len(pick)) % len(pick)]
    return _micro_for(row)


def _clash_chips(sess, n, won):
    if n == 1:
        return _chips(("steady_the_line", "Steady the men beside you"),
                      ("onward_1", "The line moves"))
    if n == 2:
        d = sess.get("downed")
        if d and sess.get("downed_result") == "pending" \
                and sess.get("station") in ("line", "reserve"):
            verb = "Stand over" if d["fate"] == "dead" else "Drag free"
            return _chips(("stand_over", f"{verb} {d['name']}"),
                          ("onward_2", "Hold your place"))
        return _chips(("onward_2", "Hold on"))
    # n == 3
    if won:
        return _chips(("ride_them_down", "Let the horsemen ride"),
                      ("let_them_run", "Let them run"),
                      ("onward_3", "See it through"))
    return _chips(("stand_rearguard", "Stand with the rearguard"),
                  ("run", "Ride from the field"),
                  ("onward_3", "See it through"))


def _act_flavor_1(conn, st, sess, action, words):
    war = _war_row(conn, sess["war_id"])
    det = we._det(war["detail"])
    _journal(conn, "In the charge you kept the men beside you on their "
                   "feet, and they knew it.",
             f"field_steady_{sess['war_id']}_{sess['day']}")
    sess["phase"] = "clash2"
    _save_session(conn, sess, state=st)
    return {"ok": True, "scene": _clash_scene(conn, war, det, sess, 2)}


def _act_advance(conn, st, sess, action, words):
    war = _war_row(conn, sess["war_id"])
    det = we._det(war["detail"])
    n = int(action[-1])
    if n == 2 and sess.get("downed_result") == "pending":
        sess["downed_result"] = "unattempted"
    if n >= 3:
        return _act_resolve(conn, st, sess)
    sess["phase"] = f"clash{n + 1}"
    _save_session(conn, sess, state=st)
    return {"ok": True, "scene": _clash_scene(conn, war, det, sess, n + 1)}


def _act_save(conn, st, sess, action, words):
    """Stand over the downed man — the one chip that can better a fate.
    Keyed roll vs the station's threshold; the original roll stays the
    no-intervention truth (equivalence whitelists the saved soul)."""
    d = sess.get("downed")
    if not d or sess.get("downed_result") != "pending":
        return _deflect("no one lies within your reach")
    if sess.get("station") not in FIELD_SAVE_P:
        return _deflect("you are too far back to reach the fallen")
    war = _war_row(conn, sess["war_id"])
    det = we._det(war["detail"])
    r = we.h01(f"field_save|{war['id']}|{sess['day']}|{d['cid']}")
    save_p = FIELD_SAVE_P[sess["station"]] + (DESTRIER_CHARGE_SAVE_BONUS if sess.get("destrier") else 0.0)
    if r < save_p:
        sess["downed_result"] = "saved"
        sess["holds"] = []
        _apply_save(conn, war, d, sess["day"])
        line = (f"You stand over {d['name']} until hands pull the fallen clear. "
                f"{d['name']} is carried off the field alive.")
        _journal(conn, f"{d['name']} lives because you stood over the fallen "
                       f"on the field.",
                 f"field_save_{war['id']}_{sess['day']}")
    else:
        sess["downed_result"] = "lost"
        if d["fate"] == "dead":
            # He becomes the dying man: the queued death moves to next
            # dawn so the aftermath finds him, and the hold carries him
            # through the night of the scene.
            _requeue_death(conn, d["cid"], (sess["day"] + 1) * 1440 + 360)
            sess["holds"] = [d["cid"]]
            line = (f"You reach {d['name']} and it is not enough. They "
                    f"carry {d['name']} to the rear, and the light is going "
                    f"out.")
        else:
            sess["holds"] = []
            line = (f"You cut toward {d['name']} and the press closes "
                    f"like a door. When it opens the place is empty — taken, "
                    f"alive, under their banners.")
    sess["phase"] = "clash3"
    _save_session(conn, sess, state=st)
    rep, won, _side = _player_side_rep(conn, war, det)
    scene = _clash_scene(conn, war, det, sess, 3)
    scene["narration"] = [line] + scene["narration"]
    return {"ok": True, "scene": scene}


def _apply_save(conn, war, d, day_ord):
    """The mechanics of a made save: the queued death is unwritten (or the
    prisoner edge undone), the man is hurt but alive, and he will carry
    what you did for the rest of his life."""
    pid, _t = we._player_and_titles(conn)
    if d["fate"] == "dead":
        pend = de._load_blob(conn, "pending_deaths")
        keep = [p for p in pend if p.get("cid") != d["cid"]]
        if len(keep) != len(pend):
            de._save_blob(conn, "pending_deaths", keep)
    else:
        # D3: the dungeon's door; he stays on the field beside his saviour
        # (no road home, no eviction from the live field).
        from db import dungeon
        if dungeon.edge_of(conn, d["cid"]) and \
                dungeon.edge_of(conn, d["cid"])[1] == war["id"]:
            dungeon.release(conn, d["cid"], "saved", day_ord, send_home=False,
                            evict=False)
    conn.execute("MATCH (c:Character {id: $c}) SET c.health = "
                 "CASE WHEN c.health + $dh < $fl THEN $fl "
                 "ELSE c.health + $dh END",
                 {"c": d["cid"], "dh": SAVED_HEALTH_COST,
                  "fl": WOUND_HEALTH_FLOOR})
    try:
        from db import conditions
        conditions.add(
            conn,
            d["cid"],
            "wound",
            3,  # the -25 carry-off cost, as the road / tourney hurts (B1)
            _now_min(conn) or (int(day_ord) * 1440 + 720),
            source="battle",
            detail="a bad wound taken defending the lord",
            hp_cost=0,
        )
    except Exception as exc:
        print(f"[war_field] save condition error for {d['cid']}: {exc}")
    if pid:
        we._bump_opinion(conn, d["cid"], pid, SAVED_OPINION)
        _bump_trust(conn, d["cid"], pid, SAVED_TRUST)
        _npc_memory(conn, d["cid"], pid,
                    f"mem_field_{war['id']}_{d['cid']}",
                    f"He stood over me on the field near "
                    f"{we._strip(we._det(war['detail']).get('goal_name', 'the walls'))} "
                    f"when the line broke. I owe him my life.")


def _bump_trust(conn, a_cid, b_cid, delta):
    row = we._one(conn, "MATCH (a:Character {id: $a})-[t:TRUST_OF]->"
                        "(b:Character {id: $b}) RETURN t.score",
                  {"a": a_cid, "b": b_cid})
    if row is None:
        try:
            conn.execute("MATCH (a:Character {id: $a}), "
                         "(b:Character {id: $b}) "
                         "CREATE (a)-[:TRUST_OF {score: $s}]->(b)",
                         {"a": a_cid, "b": b_cid, "s": int(delta)})
        except Exception:
            pass
    else:
        s = max(-100, min(100, int(row[0] or 0) + int(delta)))
        conn.execute("MATCH (a:Character {id: $a})-[t:TRUST_OF]->"
                     "(b:Character {id: $b}) SET t.score = $s",
                     {"a": a_cid, "b": b_cid, "s": s})


def _npc_memory(conn, cid, about_cid, mid, summary):
    """A permanent memory on the NPC (the player_api shape, deterministic
    id, once-ever) — it surfaces in his dialogue forever."""
    if we._one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id",
               {"id": mid}):
        return
    row = we._one(conn, "MATCH (g:GameState) RETURN g.current_date, "
                        "g.current_time")
    import datetime as _dt
    conn.execute(
        "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, "
        "memory_type: 'journal', current_date: $d, current_time: $t, "
        "importance: 5, emotional_resonance: 5, moments: '', deed_id: ''})",
        {"id": mid, "s": summary,
         "d": row[0] if row else _dt.date(1066, 1, 1),
         "t": row[1] if row and row[1] is not None else 480})
    conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                 "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": cid, "m": mid})
    conn.execute("MATCH (m:MemoryNode {id: $m}), (a:Character {id: $a}) "
                 "CREATE (m)-[:ABOUT_CHARACTER]->(a)",
                 {"m": mid, "a": about_cid})


def _requeue_death(conn, cid, at_minute):
    pend = de._load_blob(conn, "pending_deaths")
    changed = False
    for p in pend:
        if p.get("cid") == cid:
            p["at"] = int(at_minute)
            changed = True
    if changed:
        de._save_blob(conn, "pending_deaths", pend)


def _act_flavor_3(conn, st, sess, action, words):
    war = _war_row(conn, sess["war_id"])
    if action == "ride_them_down":
        _journal(conn, "You let the horsemen ride the rout down. It is "
                       "always done, and it is never clean.",
                 f"field_pursuit_{sess['war_id']}_{sess['day']}")
    elif action == "let_them_run":
        _journal(conn, "You held the riders back and let beaten men run. "
                       "Some will call it mercy, some waste.",
                 f"field_mercy_{sess['war_id']}_{sess['day']}")
    elif action == "stand_rearguard":
        _journal(conn, "You stood with the rearguard while the host came "
                       "off the field. Men will remember who faced about.",
                 f"field_rearguard_{sess['war_id']}_{sess['day']}")
    return _act_resolve(conn, st, sess)


def _act_flee(conn, st, sess, action, words):
    sess["fled"] = True
    _journal(conn, "You rode from the field while the line still held "
                   "its shape. The story will travel home ahead of you.",
             f"field_fled_{sess['war_id']}_{sess['day']}")
    return _act_resolve(conn, st, sess)


def personal_combat_mods(conn, cid, *, night_bonus=False):
    """Live personal roll modifiers: martial//2, arms gear, conditions, vampire night."""
    if conn is None or not cid:
        return {"martial_bonus": 0, "gear_bonus": 0, "cond_pen": 0, "vamp_bonus": 0}
    mb, gb, cp, vb = we.martial_of(conn, cid) // 2, 0, 0, 0
    try:
        from db import arms
        gb = int(arms.protection_of(conn, cid) or 0) + int((arms.WEAPONS.get(arms.weapon_of(conn, cid)) or {}).get("dl") or 0) + (2 if arms.shield_of(conn, cid) else 0)
    except Exception: pass
    try: from db import conditions; cp = int(conditions.roll_penalty(conditions.conditions_of(conn, cid)) or 0)
    except Exception: pass
    if night_bonus:
        try:
            from db import vampire as _vamp, vampire_sun as _vsun
            if _vamp.is_vampire_cid(conn, cid) and not _vsun.sun_up(*we._clock_date_min(conn)): vb = 3
        except Exception: pass
    return {"martial_bonus": mb, "gear_bonus": gb, "cond_pen": cp, "vamp_bonus": vb}


def personal_band(war_id, day_ord, pid, station, won, fled=False,
                  shriven=False, blessed=False, mercy=False, destrier=False,
                  *, martial_bonus=0, gear_bonus=0, cond_pen=0, vamp_bonus=0):
    """The personal outcome, pure — keyed BEFORE the station is chosen
    (agency shifts thresholds; it never rerolls). Probe section S sweeps
    this directly."""
    base = 1 + int(we.h01(f"field_personal|{war_id}|{day_ord}|{pid}") * 100)
    total = (base + STATION_MODS.get(station or "reserve", 0)
             + (10 if won else -10) + (15 if fled else 0)
             + (5 if shriven else 0) + (2 if blessed else 0)
             + (DESTRIER_SURVIVAL_BONUS if destrier else 0)
             + int(martial_bonus or 0) + int(gear_bonus or 0)
             - abs(int(cond_pen or 0)) + int(vamp_bonus or 0))
    lost = not won
    if total >= BAND_UNSCATHED:
        band = "unscathed"
    elif total >= BAND_MINOR:
        band = "minor"
    elif total >= BAND_GRAVE:
        band = "grave"
    else:
        band = "captured" if lost else "grave"
    if station == "line" and lost and total < 0 \
            and we.h01(f"field_death|{war_id}|{day_ord}") < FIELD_DEATH_P:
        band = "captured" if mercy else "dead"
    return band, total


def _act_resolve(conn, st, sess):
    """The personal outcome — station-weighted, keyed before the station
    was ever chosen."""
    war = _war_row(conn, sess["war_id"])
    det = we._det(war["detail"])
    rep, won, side = _player_side_rep(conn, war, det)
    pid, _t = we._player_and_titles(conn)
    hosts = we._hosts_of(conn, war["id"])
    blessed = bool(we._det((hosts.get(side) or {}).get("detail"))
                   .get("blessed"))
    use_destrier = bool(sess.get("destrier")) and (sess.get("station") or "reserve") != "hang_back"
    pmods = personal_combat_mods(conn, pid, night_bonus=we._is_raid(war))
    band, _total = personal_band(
        war["id"], sess["day"], pid, sess.get("station") or "reserve",
        won, fled=bool(sess.get("fled")), shriven=bool(sess.get("shriven")),
        blessed=blessed, mercy=False, destrier=use_destrier, **pmods)

    sess["outcome"] = {"band": band, "won": won,
                       "destrier": sess["destrier"]["name"] if use_destrier else ""}
    sess["phase"] = "resolve"
    _save_session(conn, sess, state=st)
    _apply_outcome(conn, st, war, det, sess, band, won, pid)

    coda = OUTCOME_CODAS.get((band, won),
                             OUTCOME_CODAS.get((band, False)))
    if band == "dead":
        return {"ok": True, "scene": _scene(
            "resolve", _field_title(det), [coda], [], done=True)}
    chips = _chips(("walk_the_field", "Walk the field"))
    if band == "captured":
        chips = []
    return {"ok": True, "scene": _scene(
        "resolve", _field_title(det), [coda], chips,
        done=(band == "captured"))}


def spoils_take(war_id, day_ord, banners, station):
    """The purse a won field yields — pure and keyed, probe-sweepable."""
    mult = SPOILS_STATION_MULT.get(station or "reserve", 1.0)
    jit = 0.75 + we.h01(f"spoils|{war_id}|{day_ord}") * 0.5
    take = int(round(int(banners) * SPOILS_PENCE_PER_BANNER * mult * jit))
    return max(SPOILS_MIN, min(SPOILS_MAX, take))


def _apply_outcome(conn, st, war, det, sess, band, won, pid):
    """Wounds, capture, death, glory, whispers — once, guarded by the
    session flag."""
    if sess.get("consequences_done"):
        return
    sess["consequences_done"] = True
    _save_session(conn, sess, state=st)
    goal = we._strip(det.get("goal_name", "the field"))
    day = sess["day"]

    if band in ("minor", "grave") and pid:
        dh = WOUND_MINOR_HEALTH if band == "minor" else WOUND_GRAVE_HEALTH
        conn.execute("MATCH (c:Character {id: $c}) SET c.health = "
                     "CASE WHEN c.health + $dh < $fl THEN $fl "
                     "ELSE c.health + $dh END",
                     {"c": pid, "dh": dh, "fl": WOUND_HEALTH_FLOOR})
        try:
            from db import conditions
            sev = 2 if band == "minor" else 4
            detail = "minor battle wound" if band == "minor" else "grievous battle wound"
            conditions.add(
                conn,
                pid,
                "wound",
                sev,
                _now_min(conn) or (int(day) * 1440 + 720),
                source="battle",
                detail=detail,
                hp_cost=0,
            )
        except Exception as exc:
            print(f"[war_field] battle wound condition error for {pid}: {exc}")
        if band == "grave":
            row = we._one(conn, "MATCH (c:Character {id: $c}) "
                                "RETURN c.physical_traits", {"c": pid})
            traits = list(row[0] or []) if row else []
            if "Old Wound" not in traits:
                conn.execute("MATCH (c:Character {id: $c}) "
                             "SET c.physical_traits = $t",
                             {"c": pid, "t": traits + ["Old Wound"]})
            _journal(conn, "The wound closes wrong. Cold mornings will "
                           "find it ever after.",
                     f"field_oldwound_{war['id']}_{day}")

    # Glory or whispers — by the station he CHOSE.
    station = sess.get("station") or ""
    marshal = _seat_marshal_cid(conn, pid)
    liege = _liege_cid(conn, war, det)
    cmd = _host_commander_cid(conn, war, det)
    if sess.get("fled"):
        for who in (liege, marshal):
            we._bump_opinion(conn, who, pid, FLED_OPINION)
        try:
            we._mint_event(conn, war, "war_flight", day,
                           "The story of the field reached home before "
                           "its count did: they say he left it while the "
                           "line still held.")
        except Exception:
            pass
    elif station == "hang_back":
        for who in (cmd, marshal):
            we._bump_opinion(conn, who, pid, CRAVEN_OPINION)
        _journal(conn, "The men saw where you stood, and where you "
                       "did not.",
                 f"field_craven_{war['id']}_{day}")
    else:
        _journal(conn, f"You stood at the field near {goal}. Men who "
                       f"were there will tell it all their lives.",
                 f"field_glory_{war['id']}_{day}")

    # The spoils of a won field (finances M4): what the dead no longer
    # need. Only for a lord the men SAW there — never for the fled, the
    # hindmost, the captured, or the dead. Session-guarded like the rest.
    if (won and pid and not sess.get("fled")
            and (sess.get("station") or "") != "hang_back"
            and band in ("unscathed", "minor", "grave")):
        try:
            from db import finance_model as _fm
            from db import trade_catalog as _tc
            hosts = we._hosts_of(conn, war["id"])
            _rep, _won2, side2 = _player_side_rep(conn, war, det)
            foe = hosts.get("attacker" if side2 == "defender"
                            else "defender") or {}
            banners = int(foe.get("banners") or 0)
            spoils = spoils_take(war["id"], day, banners,
                                 sess.get("station"))
            # The purse comes out of the BEATEN side's chest (its leading
            # title), as much as it holds - an empty chest yields none, and
            # no coin is minted from the field.
            from db import purse as _purse
            foe_top = war.get("defender_title" if side2 == "attacker"
                              else "attacker_title") or ""
            spoils = _purse.transfer(
                conn, (_purse.TITLE, foe_top), (_purse.CHAR, pid), spoils,
                "war_spoils", partial=True,
                key=f"field_spoils|{war['id']}|{day}", day_ord=int(day)) if foe_top else 0
            take_line = (f"From the dead: a purse of {_fm.fmt_lsd(spoils)}"
                         if spoils > 0 else "From the dead: no coin to speak of")
            item_roll = we.h01(f"spoils_item|{war['id']}|{day}")
            acc, pick = 0.0, None
            for key, p in _tc.SPOILS:
                acc += p
                if item_roll < acc:
                    pick = key
                    break
            if pick:
                import uuid as _uuid
                import json as _json
                iid = f"item_{_uuid.uuid4().hex[:12]}"
                iname = f"{_tc.good_name(pick)} (taken near {goal})"
                conn.execute(
                    "CREATE (i:ItemNode {id: $id, name: $n, value: $v, "
                    "bonus: '', blob: $b})",
                    {"id": iid, "n": iname, "v": _tc.good_price(pick),
                     "b": _json.dumps({"good_key": pick,
                                       "prov": {"battlefield": war["id"],
                                                "day": day}})})
                conn.execute("MATCH (c:Character {id: $c}), "
                             "(i:ItemNode {id: $i}) "
                             "CREATE (c)-[:OWNS_ITEM]->(i)",
                             {"c": pid, "i": iid})
                take_line += f", and {_tc.good_name(pick).lower()}"
            _journal(conn, f"The men strip the field. {take_line}. There "
                           "will be ale in the camps tonight.",
                     f"field_spoils_{war['id']}_{day}")
        except Exception as exc:
            print(f"[field] spoils skipped: {exc}")

    if band == "captured":
        _captivity_begin(conn, war, day, st)
        we._save_state(conn, st)
        sess["done"] = True
        sess["holds"] = []
        _unstash_cast(conn, sess)
        _save_session(conn, sess, state=st)
    elif band == "dead" and pid:
        sess["done"] = True
        sess["holds"] = []
        _unstash_cast(conn, sess)
        _save_session(conn, sess, state=st)
        try:
            de.kill(conn, pid, "war", at_minute=day * 1440 + 780)
        except Exception as exc:
            print(f"[field] player death failed: {exc}")


def _seat_marshal_cid(conn, pid):
    try:
        from db.household_generator import role_key_of
        from player_api import primary_seat
        _seat_tid, county_loc = primary_seat(conn, pid)
        if not county_loc:
            return None
        seat = (county_loc,)
        forts = sorted(r[0] for r in we._rows(
            conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                  "(f:LocationNode) WHERE f.type = 'Fortification' "
                  "RETURN f.id", {"c": seat[0]}))
        for fort in forts:
            rows = we._rows(
                conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                      "(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                      "WHERE b.type = 'Structure' AND "
                      + de.alive('c') + " RETURN c.id, c.roles",
                {"f": fort})
            rows += we._rows(
                conn, "MATCH (f:LocationNode {id: $f})<-[:LOCATED_IN]-"
                      "(c:Character) WHERE " + de.alive('c') +
                      " RETURN c.id, c.roles", {"f": fort})
            for cid, rr in sorted(rows):
                try:
                    if role_key_of(rr or []) == "marshal":
                        return cid
                except Exception:
                    continue
    except Exception:
        pass
    return None


def _liege_cid(conn, war, det):
    side = _player_side(conn, war, det) or "attacker"
    top = war["attacker_title"] if side == "attacker" \
        else war["defender_title"]
    row = we._one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                        "(t:TitleNode {id: $t}) WHERE " + de.alive('c') +
                        " RETURN c.id ORDER BY c.id LIMIT 1", {"t": top})
    return row[0] if row else None


def _host_commander_cid(conn, war, det):
    side = _player_side(conn, war, det) or "attacker"
    hosts = we._hosts_of(conn, war["id"])
    return (hosts.get(side) or {}).get("commander_cid") or None


def _witness_commander(conn, war, det):
    """The lord stood on the field and saw the enemy's commander at work:
    his martial is learned (Realm Statecraft 2.2 - skills.learn_skill writes
    the KEY, never the value)."""
    pid, _t = we._player_and_titles(conn)
    if not pid:
        return
    side = _player_side(conn, war, det) or "attacker"
    other = "defender" if side == "attacker" else "attacker"
    try:
        cmd = (we._hosts_of(conn, war["id"]).get(other) or {}).get("commander_cid")
        if cmd and cmd != pid:
            from db import skills
            skills.learn_skill(conn, pid, cmd, "martial", "battle", _now_min(conn))
    except Exception as exc:
        print(f"[war_field] the enemy commander's skill unlearned: {exc}")


def _eyewitness_pin(conn, war, day_ord):
    """The man who stood in the battle never 'hears a rumor' of it."""
    pid, _t = we._player_and_titles(conn)
    if not pid:
        return
    try:
        from db import deeds, war_deeds
        did = (war_deeds.record_event(conn, war, "war_battle", day_ord)
               or war_deeds.event_deed_id(war["id"], "war_battle", day_ord))
        if did:
            deeds.learn(conn, pid, did, "saw", _now_min(conn))
    except Exception:
        pass


def _act_aftermath(conn, st, sess, action, words):
    war = _war_row(conn, sess["war_id"])
    det = we._det(war["detail"])
    rep, won, side = _player_side_rep(conn, war, det)
    sess["phase"] = "aftermath"
    _save_session(conn, sess, state=st)
    try:
        _dress_aftermath(conn, sess["war_id"])
    except Exception:
        pass
    lines = ["The field after is a country of its own. Men move across "
             "it slowly, turning things over, calling names and "
             "listening. The holy men are moving down the rows."]
    chips = []
    d = sess.get("downed")
    if d and sess.get("downed_result") == "lost" and d["fate"] == "dead":
        lines.append(f"They have laid {d['name']} by the carts. He is "
                     f"still breathing, and asking for people.")
        chips.append({"id": "kneel_beside",
                      "label": f"Kneel beside {d['name']}"})
    chips.append({"id": "ride_for_home", "label": "Ride for home"})
    return {"ok": True, "scene": _scene(
        "aftermath", _field_title(det), lines, chips, reenter=True)}


def _act_kneel(conn, st, sess, action, words):
    d = sess.get("downed")
    if not d:
        return _deflect("there is no one left to kneel beside")
    war = _war_row(conn, sess["war_id"])
    det = we._det(war["detail"])
    line = _pick(DYING_LINES,
                 f"dying|{sess['war_id']}|{sess['day']}|{d['cid']}")
    _journal(conn, f"{d['name']} died on the field near "
                   f"{we._strip(det.get('goal_name', 'the walls'))}. "
                   f"You knelt with him while the light went.",
             f"field_lastwords_{war['id']}_{sess['day']}")
    scene = _scene("aftermath", _field_title(det),
                   ["You kneel in the mud beside him. He knows you, "
                    "which is worse."],
                   _chips(("ride_for_home", "Ride for home")),
                   speech=[{"name": d["name"], "text": line}],
                   llm={"kind": "last_words", "cid": d["cid"],
                        "war_id": war["id"]})
    return {"ok": True, "scene": scene}


def _act_finish(conn, st, sess, action, words):
    war = _war_row(conn, sess["war_id"])
    det = we._det(war["detail"]) if war else {}
    d = sess.get("downed")
    if d and sess.get("downed_result") == "saved":
        _journal(conn, f"{d['name']} will be carried home, alive, "
                       f"because you stood.",
                 f"field_carried_{sess['war_id']}_{sess['day']}")
    sess["done"] = True
    sess["holds"] = []
    sess["phase"] = "done"
    _unstash_cast(conn, sess)
    _save_session(conn, sess, state=st)
    return {"ok": True, "scene": _scene(
        "done", _field_title(det),
        ["The road home is full of men walking the same way, slower "
         "than they marched out."],
        [], done=True)}


def _rite_words(conn):
    """The eve's rite in the player's own faith (bf1104c): the churches keep the chaplain
    and the shriving; every other faith names its own holy man and a plain rite. Atheism
    never reaches here (no clergy near, the petition refuses)."""
    rid = None
    try:
        from db import religion as _rel
        pid, _t = we._player_and_titles(conn)
        rid, _n = _rel.religion_of(conn, pid)
    except Exception:
        pass
    from db import religion_mechanics as _rm
    if _rm.catalog.resolve_id(rid or "rel_catholic") in _rm._CHURCH_FAITHS:
        return {"chip": "Kneel at the fires and be shriven", "holy": "chaplain",
                "done": "were shriven", "scene": "with a stole and a thumb"}
    return {"chip": "Kneel at the fires for the rite", "holy": _rm.clergy_word(rid),
            "done": "received the rite", "scene": "with low words and a steady hand"}


def _act_be_shriven(conn, today):
    """The eve's shriving line (M10 surfaces the M6 petition): one card,
    priced in piety, recorded as the fact the personal roll reads."""
    if not shrive_context(conn):
        return _deflect("no line is drawn up for the rite")
    pid, _t = we._player_and_titles(conn)
    rw = _rite_words(conn)
    try:
        from db import religion_mechanics as rm
        res = rm.petition(conn, pid, "shrive_host")
    except Exception as exc:
        print(f"[field] shriving failed: {exc}")
        return _deflect(f"the {rw['holy']} cannot be found tonight")
    if not res.get("ok"):
        return {"ok": False, "reason": res.get("reason"),
                "line": res.get("reason") or f"the {rw['holy']} shakes "
                                             "a bowed head"}
    _journal(conn, f"You knelt at the fires with the men and {rw['done']}. "
                   "Whatever tomorrow does, it does to a "
                   "clean soul.", f"field_shriven_{today}")
    return {"ok": True, "scene": _scene(
        "eve", "The camp at the front",
        [f"The {rw['holy']} works down the kneeling line {rw['scene']}, "
         "and the fires burn small and orange along "
         "the hedge. When it is your turn it is quick, and quieter "
         "than you expected.",
         "Whatever tomorrow does, it does to a clean soul."],
        [], done=True)}


def _act_too_late(conn, today):
    for war in _serving_wars(conn):
        det = we._det(war["detail"])
        if int(det.get("last_campaign_day") or 0) == today \
                and (det.get("battle") or {}).get("battle"):
            _journal(conn, "You came too late to the field near "
                     + we._strip(det.get("goal_name", "the walls")) + ".",
                     f"field_late_{war['id']}_{today}")
            return {"ok": True, "scene": _scene(
                "too_late", _field_title(det),
                [_pick(TOO_LATE_LINES, f"late|{war['id']}|{today}")],
                [], done=True)}
    return _deflect("the roads hold no fresher field")


def _scene_for(conn, sess):
    """Rebuild the current scene from storage — refresh, crash, restart
    all resume here."""
    war = _war_row(conn, sess["war_id"])
    det = we._det(war["detail"]) if war else {}
    phase = sess.get("phase")
    if phase == "oration":
        cmd_name = _commander_name(conn, war, det)
        return _scene("oration", _field_title(det),
                      [f"{cmd_name} sits his horse before the line."],
                      _chips(("add_words", "Add your voice"),
                             ("keep_silence", "Keep your silence")),
                      speech=[{"name": cmd_name, "text": _pick(
                          ORATIONS,
                          f"oration_pick|{sess['war_id']}|{sess['day']}")}],
                      input_={"placeholder": "Add your word to the line…"})
    if phase == "station":
        return _scene("station", _field_title(det),
                      ["The sergeants are calling men to their places."],
                      _station_chips())
    if phase in ("clash1", "clash2", "clash3"):
        return _clash_scene(conn, war, det, sess, int(phase[-1]))
    if phase == "resolve":
        out = sess.get("outcome") or {}
        coda = OUTCOME_CODAS.get((out.get("band"), out.get("won")),
                                 OUTCOME_CODAS.get((out.get("band"),
                                                    False))) or \
            "The day is over."
        return _scene("resolve", _field_title(det), [coda],
                      _chips(("walk_the_field", "Walk the field")))
    if phase == "aftermath":
        st = we._load_state(conn)
        return _act_aftermath(conn, st, sess, "resume", None)["scene"]
    return _scene(phase or "done", _field_title(det),
                  ["The field is quiet."], [], done=True)
