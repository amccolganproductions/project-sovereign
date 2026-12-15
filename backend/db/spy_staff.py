"""
spy_staff.py - Epic C6a: the SPYMASTER'S STAFF. The seated spymaster no longer rides abroad;
he HANDLES people - placed AGENTS (the lord's own courtiers sent to a foreign court) and
INFORMERS (souls of a rival household bought where they stand). Everything they learn comes
home as a REPORT through db/carriers.py (the ONE pipeline): it rides the road, it is held for
'Hear his news' at home or written as a letter when the lord is away, and NOTHING is written
onto the lord - realm_knowledge, KNOWS_DEED, a claim, the coin - before it has reached him.

THE STORE. finance_state (finance_engine._load_state/_save_state - the one writer discipline
officer_missions uses; never inside a multi-statement transaction), under:
    spy_agents   {agent_id: AgentRec}     informers  {inf_id: InformerRec}
    spy_suggestions {owner_pid: {open_cid, raised_day, cooldown_until}}
    spy_alert    {target_tid: until_day}  (a court on its guard after a detected partial act)
    spy_bonus    {"owner|task|target": +p} (a partial result eases the next try)
    pending_player_ambush [..]            (a blade sent for the PLAYER, fought when he is awake)
    spy_seq / spy_month / spy_last_day / spy_ai_month
There is NO second report or pending-news store: spy_reports/pending_news of the first spec
are the carriers' items (carriers.dispatch_report), 'Hear his news' is C3's word chip.

AgentRec: id, owner_pid, title_id, cid, state (roster|travelling|running|awaiting_orders|
  recalling|riding_home|caught|dead|defected), target_tid, dest_fort, home_fort, task,
  task_target_cid, task_sub, started_day, arrive_day, due_day, home_day, road_days,
  physical, errand_id, order_inst, order{}, stipend_d, paid_mk, unpaid_months, loot_d,
  last_result, awaiting_ready (True once the outcome report has been DELIVERED), report_id
  (the carriers item of the last outcome), notice_id (a catch/death/defection notice),
  owner_knows (the notice was delivered), turned ('' | double | false_reports | open),
  turned_to, turned_deed_id, exposed, ai.
InformerRec: id, owner_pid, title_id, cid, host_ruler, target_tid, host_fort, station,
  stipend_d, state (sounding|active|paused|caught|dismissed|dead|defected), recruited_day,
  ready_day, paid_mk, unpaid_months, deed_id, turned, turned_to, turned_deed_id, exposed,
  owner_knows, notice_id, ai.

THE LAWS (specs c6a Part 3, rulings c6a.0/c6a.1, user 10-31/11-01):
  * Orders and stand-downs to an abroad agent travel as diplomacy instruments to him
    (courier_days); he does not turn a task over until the rider has come.
  * A task is CK3-shaped: a period, then success / partial / failure by intrigue against the
    host court's watch, then 'continue?' for the lord. NO hard cap on the staff: past the
    spymaster's handler span the odds fall, the catch odds rise, the informers report less.
  * Spies are CATCHABLE - lying low (~1 %/day) and a per-act risk, heightened at war (spies
    STAY at war; envoys go home). A caught informer may NAME his payer (~25 %, +20 Craven,
    -15 Brave): a grudge (opinion), never formal proof or a war cause.
  * Defection: a spy may go over openly, or turn double / false-reporting (the host's
    spymaster turning a captured man is the same door). The deeds are F1's spy_defected /
    informer_service.
  * A 'kill' task strikes through C2/C4's doors: conditions.add poison (treatable), fight.quick
    for an NPC; against the PLAYER never a death off-screen - poison is the physician's to
    treat, a blade is a waking ambush fight (pop_waking_ambush). An NPC ruler may task a kill
    on the player only with a grudge/rivalry, or (user 11-01) when he is ambitious or
    deceitful and stands in the player's line of succession.
  * Coin only through purse.transfer; covert stipends ride a 'missions' waterfall line with
    informer_payees (never the wage book); a covert theft is neutral on the ledger.
  * No canned voice: facts are plain sentences for the model; the letter is carriers'.
"""
import json
import zlib

# ----------------------------------------------------------------------------- numbers
ENVOY_STIPEND_FALLBACK = 60
AGENT_STIPEND = 60                 # d/month; diplomacy.ENVOY_STIPEND (review 15: 60, not 90)
INFORMER_STIPEND = {"low": 30, "mid": 60, "high": 90}
RECRUIT_OUTREACH_COST = 60         # a remote sounding's go-between, paid into the target county's folk

BASE_CATCH_DAY = 0.01              # ~1 %/day lying low at equal intrigue, the host spymaster home
INFORMER_PASSIVE_MULT = 0.5        # local in his own hall: half as conspicuous
ALERT_BONUS_DAY = 0.01             # +1 %/day at a court that detected a partial act (30 days)
ALERT_DAYS = 30
WAR_CATCH_BONUS = 0.005            # heightened wartime watch (spies STAY at war)
SUGGEST_COOLDOWN_MIN = 15
SUGGEST_COOLDOWN_MAX = 30
SOUNDING_DAYS = 9                  # a remote outreach's patience beyond the road
AI_SPY_CAP = 10                    # new placements / soundings a month, world-wide
AI_RULER_P = 0.35                  # an AI ruler's monthly chance to act on his staff
NAME_PAYER_P = 0.25                # a caught informer names his payer under questioning
NAME_PAYER_CRAVEN = 0.20
NAME_PAYER_BRAVE = -0.15
NAMED_OPINION = -15
CAUGHT_OPINION = -20
KILL_GRUDGE_OPINION = -40          # an NPC ruler's opinion of the player at/below which a kill is a grudge
AMBUSH_KEEP_DAYS = 30              # a queued ambush older than this is forgotten
LOOT_ROLL = 120                    # steal: min(chest // 12, LOOT_ROLL + 15 * intrigue)
UNREST_STEP = {"success": 12, "partial": 6}
SPY_STATES_ABROAD = ("travelling", "running", "awaiting_orders", "recalling", "riding_home")
SPY_STATES_ACTIVE = ("travelling", "running", "awaiting_orders", "recalling")
SPY_STATES_PRESENT = ("running", "awaiting_orders", "recalling")
SERVANT_LIKE_KEYS = frozenset({"page", "handmaid", "guard_sergeant", "squire", "companion",
                               "keeper_of_linen", "kitchen_boy", "huntsman", "falconer"})

TASKS = {
    "watch":          {"label": "Keep watch",       "days": (14, 21), "base_p": 0.62, "act_risk": 0.02},
    "recruit_locals": {"label": "Recruit informer", "days": (16, 26), "base_p": 0.52, "act_risk": 0.07},
    "sow_unrest":     {"label": "Sow unrest",       "days": (18, 28), "base_p": 0.50, "act_risk": 0.08},
    "forge":          {"label": "Forge papers",     "days": (20, 30), "base_p": 0.46, "act_risk": 0.08},
    "copy_book":      {"label": "Copy books",       "days": (14, 24), "base_p": 0.48, "act_risk": 0.09},
    "steal":           {"label": "Steal coin",       "days": (14, 24), "base_p": 0.45, "act_risk": 0.10},
    "kill":            {"label": "Kill target",      "days": (21, 35), "base_p": 0.36, "act_risk": 0.18},
    "sabotage_stores": {"label": "Sabotage stores",  "days": (14, 24), "base_p": 0.44, "act_risk": 0.14},
    "sabotage_works":  {"label": "Sabotage works",   "days": (16, 26), "base_p": 0.42, "act_risk": 0.14},
    "foment_graft":    {"label": "Foment graft",     "days": (16, 26), "base_p": 0.46, "act_risk": 0.12},
}
_SABOTAGE_WORKS = ("armoury", "stables", "barracks", "walls", "granary")
_SABOTAGE_CATCH_DEED = {"sabotage_stores": "ravage_lands", "sabotage_works": "ravage_lands",
                        "foment_graft": "embezzlement"}

_PLOT_DEED_KINDS = ["plot_begun", "conspired", "pledged"]
SPY_POST_KEY = "spy:agent"
_OFFER_DOOR = None                 # C6b Part 7 registers its 'Offer a post' door here


# ----------------------------------------------------------------------------- tiny helpers

def h01(key):
    return (zlib.crc32(str(key).encode()) % 100_000) / 100_000.0


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _fe():
    from db import finance_engine
    return finance_engine


def _om():
    from db import officer_missions
    return officer_missions


def _rows(conn, q, p=None):
    return _fe()._rows(conn, q, p)


def _one(conn, q, p=None):
    return _fe()._one(conn, q, p)


def _today(conn):
    from db import realm_knowledge as rk
    return int(rk.today_ord(conn))


def _player(conn):
    from db import realm_knowledge as rk
    return rk.player_id(conn) or ""


def _minute(day):
    """The game minute a day-granular step stamps its writes with (replay-safe: the same on
    every replay of the day; review 18)."""
    return int(day) * 1440 + 600


def _name(conn, cid):
    return _om()._name(conn, cid) if cid else ""


def _alive(conn, cid):
    return bool(cid) and _om()._alive(conn, cid)


def _skill(conn, cid, name="intrigue", cache=None):
    if not cid:
        return 0
    key = (cid, name)
    if cache is not None and key in cache:
        return cache[key]
    v = _om()._skill(conn, cid, name)
    if cache is not None:
        cache[key] = v
    return v


def _opinion(conn, a, b):
    return int(_om().rel(conn, a, b, "opinion") or 0) if a and b else 0


def _traits(conn, cid):
    return _om()._traits_of(conn, cid) if cid else set()


def _bump(conn, a, b, delta):
    _fe()._bump_opinion(conn, a, b, delta)


def _guard(label, fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception as exc:
        print(f"[spies] {label} skipped: {exc}")
        return None


def _ensure(state):
    state.setdefault("spy_agents", {})
    state.setdefault("informers", {})
    state.setdefault("spy_suggestions", {})
    state.setdefault("spy_alert", {})
    state.setdefault("spy_bonus", {})
    state.setdefault("pending_player_ambush", [])
    return state


def _new_id(state, prefix, day):
    n = int(state.get("spy_seq") or 0) + 1
    state["spy_seq"] = n
    return f"{prefix}_{int(day)}_{n}"


def _load(conn, state):
    own = state is None
    if own:
        state = _fe()._load_state(conn)
    return _ensure(state), own


def _save(conn, state, own):
    if own:
        _fe()._save_state(conn, state)


def _mk(day):
    return _om()._month_key(day)


def _graph(conn, g=None):
    return g if g is not None else _om()._graph(conn)


def _top_of(g, cid):
    return _om()._top_title_of(g, cid) if cid else ""


def _is_ai(conn, owner_pid):
    return bool(owner_pid) and owner_pid != _player(conn)


def _agents(state):
    return state.get("spy_agents") or {}


def _informers(state):
    return state.get("informers") or {}


def _words(n, one, many, none):
    n = int(n)
    return none if n <= 0 else (one if n == 1 else many.format(n=n))


def _norm_copy_target(raw):
    v = str(raw or "").strip().lower()
    return "muster_roll" if v in ("muster", "muster_roll") else "ledger"


def _copy_target_of(agent):
    if (agent or {}).get("task") != "copy_book":
        return ""
    return _norm_copy_target(agent.get("task_target") or agent.get("task_sub"))


def _task_label(task, agent=None):
    base = TASKS.get(task, {}).get("label", "")
    if task == "copy_book" and base and agent is not None:
        tgt = _copy_target_of(agent)
        if tgt:
            return f"{base} ({'Muster Roll' if tgt == 'muster_roll' else 'Ledger'})"
    return base


# ----------------------------------------------------------------------------- the handler

def seat_spymaster(conn, ruler_cid, state=None, day=None):
    """(spymaster_cid, his intrigue, at_home). at_home is dungeon._spymaster_at_home: seated,
    free, not held. ('', 0, False) with no spymaster."""
    sm = _om().seat_holder(conn, ruler_cid, "spymaster") or ""
    if not sm:
        return "", 0, False
    from db import dungeon
    st = state if state is not None else None
    home = bool(dungeon._spymaster_at_home(conn, ruler_cid, state=st, day=day))
    return sm, int(_skill(conn, sm, "intrigue")), home


def handler_span(spymaster_intrigue, at_home=True):
    """How many people one spymaster keeps well in hand: 0 away; 1 + intrigue // 4."""
    if not at_home:
        return 0
    return max(1, 1 + int(spymaster_intrigue) // 4)


def staff_overload(state, owner_pid, span):
    """(n_active, over). No hard cap: `over` degrades the odds (see task_odds)."""
    n = sum(1 for a in _agents(state).values()
            if a.get("owner_pid") == owner_pid and a.get("state") in SPY_STATES_ACTIVE)
    n += sum(1 for i in _informers(state).values()
             if i.get("owner_pid") == owner_pid and i.get("state") == "active")
    return n, max(0, n - int(span))


def _handler(conn, state, owner_pid, day, ai=False):
    """(handler_cid, intrigue, at_home) for placing and rolling: the seated spymaster; an AI
    ruler with none may handle his own staff when his own intrigue is 10 or more."""
    sm, sm_int, home = seat_spymaster(conn, owner_pid, state, day)
    if sm or not ai:
        return sm, sm_int, home
    own = int(_skill(conn, owner_pid, "intrigue"))
    return (owner_pid, own, True) if own >= 10 else ("", 0, False)


def host_watch_skill(conn, state, host_ruler, day, cache=None):
    """The host court's watch: his spymaster's intrigue when he is home, else half the ruler's."""
    if not host_ruler:
        return 2
    key = ("hw", host_ruler, int(day))
    if cache is not None and key in cache:
        return cache[key]
    sm, sm_int, home = seat_spymaster(conn, host_ruler, state, day)
    v = sm_int if (sm and home) else max(2, int(_skill(conn, host_ruler, "intrigue", cache)) // 2)
    if cache is not None:
        cache[key] = v
    return v


def register_offer_door(fn):
    """C6b Part 7 registers its 'Offer a post' acceptance door here: fn(conn, owner_pid, cid,
    post_detail) -> {"ok", "status", ...}. Until one is registered the formula gate answers
    (ruling c6a.1: 'a C6a formula fallback only until C6b lands')."""
    global _OFFER_DOOR
    _OFFER_DOOR = fn


def _default_offer_door(conn, owner_pid, cid, post_detail):
    """The 'Offer a post' door itself (ruling c6a.1 A1): an enriched keep soul is ASKED, face to
    face when he is in the lord's keep, else by letter. -> offers.make's result."""
    from db import household_roles, offers
    try:
        same = bool(household_roles.fort_of(conn, cid)) and             household_roles.fort_of(conn, cid) == household_roles.fort_of(conn, owner_pid)
    except Exception:
        same = False
    return offers.make(conn, owner_pid, cid, "household_service", detail=dict(post_detail),
                       channel="parley" if same else "letter")


# ----------------------------------------------------------------------------- candidates

def _war_pair(conn, a_top, b_top, g=None):
    if not a_top or not b_top:
        return False
    try:
        return bool(_om()._at_war(conn, _graph(conn, g), a_top, b_top))
    except Exception:
        return False


def _busy_cids(conn, state, owner_pid):
    """Souls not free to be taken onto the staff: placed or rostered agents (any owner),
    active informers, posted envoys."""
    out = {a.get("cid") for a in _agents(state).values()
           if a.get("state") not in ("caught", "dead", "defected")}
    out |= {i.get("cid") for i in _informers(state).values() if i.get("state") in ("sounding", "active", "paused")}
    try:
        from db import diplomacy
        out |= set(diplomacy.envoy_cids(conn))
    except Exception:
        pass
    out.discard(None)
    return out


def agent_candidates(conn, owner_pid, state=None):
    """Who the lord might take onto the spy staff: living adults of his seat's household who
    are no ruler, councillor, prisoner, servant, away, envoy or agent already. Sorted
    (-intrigue, cid). [{"cid","name","intrigue","intrigue_word","role","on_roster","placeholder"}]"""
    state, _own = _load(conn, state)
    from db import household_roles as hr, household_generator as hg, noble_travel, skills
    g = _graph(conn)
    fort = _om()._seat_fort(conn, owner_pid)
    if not fort:
        return []
    ids = set(hr._fort_resident_ids(conn, fort))
    ids |= {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.serves_cid = $p AND NOT coalesce(c.is_dead, false) "
              "RETURN c.id", {"p": owner_pid})}
    ids.discard(owner_pid)
    if not ids:
        return []
    today = _today(conn)
    info = {}
    for cid, nm, dob, roles, ph, council, serves in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND NOT coalesce(c.is_dead, false) "
                  "RETURN c.id, c.name, c.dob, c.roles, coalesce(c.is_placeholder, false), "
                  "coalesce(c.council_of, ''), coalesce(c.serves_cid, '')", {"ids": sorted(ids)}):
        info[cid] = (nm, dob, list(roles or []), bool(ph), council)
    if not info:
        return []
    rulers = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                                        "WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": sorted(info)})}
    held = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
                                      "WHERE c.id IN $ids RETURN c.id", {"ids": sorted(info)})}
    away = set(noble_travel.away_cids(conn) or ())
    busy = _busy_cids(conn, state, owner_pid)
    on_roster = {a.get("cid") for a in _agents(state).values()
                 if a.get("owner_pid") == owner_pid and a.get("state") == "roster"}
    out = []
    for cid in sorted(info):
        nm, dob, roles, ph, council = info[cid]
        if cid in rulers or council or cid in held or cid in away or (cid in busy and cid not in on_roster):
            continue
        try:
            age = (today - dob.toordinal()) / 365.25 if dob else 30
        except Exception:
            age = 30
        if age < 16:
            continue
        key = hg.role_key_of(roles)
        rank = (hg.ROLE_CATALOG.get(key) or {}).get("rank") if key else None
        if key in hg.SERVANT_AUTO_REFILL_ROLES or key in SERVANT_LIKE_KEYS or rank in ("low", "garrison") \
                or any(str(r).strip().lower() == "cupbearer" for r in roles) or "Player" in roles:
            continue
        v = int(_skill(conn, cid, "intrigue"))
        out.append({"cid": cid, "name": nm or "", "intrigue": v,
                    "intrigue_word": skills.skill_word("intrigue", v),
                    "role": (hg.ROLE_CATALOG.get(key) or {}).get("title") if key else
                    ("Courtier" if roles else ""),
                    "on_roster": cid in on_roster, "placeholder": ph})
    out.sort(key=lambda c: (-c["intrigue"], c["cid"]))
    return out


def accept_formula(conn, owner_pid, cid, day=None):
    """The formula gate for a placeholder or an off-screen NPC: his regard of the lord, his
    honour and greed. Keyed on (cid, lord, day): the same answer on a replay."""
    from db import temperament
    vals = temperament.values_of(conn, cid)
    op = _opinion(conn, cid, owner_pid)
    p = _clamp(0.55 + op / 150.0 - max(0, vals.get("honour", 0)) / 250.0
               + max(0, vals.get("greed", 0)) / 400.0, 0.05, 0.95)
    return h01(f"spy_accept|{cid}|{owner_pid}|{int(day if day is not None else _today(conn))}") < p


def eligible_spy_posts_for(conn, owner_pid, cid, state=None):
    """The seam for C6b's 'Offer a post': the spy posts this soul could be offered by this lord
    ([] when he cannot be). [{"post_key": "spy_agent", "family": "spy", "post": "spy_agent", "label", "stipend_d"}]
    (post_key: household_roles.eligible_posts_for keeps only posts that carry one)."""
    try:
        cands = {c["cid"]: c for c in agent_candidates(conn, owner_pid, state)}
    except Exception as exc:
        print(f"[spies] eligible_spy_posts_for skipped: {exc}")
        return []
    c = cands.get(cid)
    if not c or c["on_roster"]:
        return []
    # the SHAPE household_roles._post / offers._dispatch_contract read: post_key, family, role, label
    return [{"post_key": SPY_POST_KEY, "family": "spy", "role": "Spy", "seat": "", "fort_id": "",
             "target_tids": [], "label": "Spy (placed agent)", "skill": "intrigue",
             "filled_by": "", "filled_name": "", "post": "spy_agent",
             "stipend_d": AGENT_STIPEND, "intrigue": c["intrigue"], "placeholder": c["placeholder"]}]


def _roster_rec(conn, state, owner_pid, cid, day, ai=False):
    g = _graph(conn)
    aid = _new_id(state, "sag", day)
    top = _top_of(g, owner_pid)
    rec = {"id": aid, "owner_pid": owner_pid, "title_id": top, "cid": cid, "state": "roster",
           "target_tid": "", "dest_fort": "", "home_fort": _om()._seat_fort(conn, owner_pid) or "",
           "task": "", "task_target_cid": "", "task_target": "", "task_sub": "", "started_day": int(day),
           "arrive_day": 0, "due_day": 0, "home_day": 0, "road_days": 0, "physical": False,
           "errand_id": "", "order_inst": "", "order": {}, "stipend_d": AGENT_STIPEND,
           "paid_mk": _mk(day), "unpaid_months": 0, "loot_d": 0, "last_result": "",
           "awaiting_ready": False, "report_id": "", "notice_id": "", "owner_knows": True,
           "turned": "", "turned_to": "", "turned_deed_id": "", "exposed": False, "ai": bool(ai)}
    state["spy_agents"][aid] = rec
    return rec


def appoint_from_offer(conn, owner_pid, cid, post_detail=None, day=None, state=None):
    """The soul ACCEPTED the offered spy post (C6b's door, or the formula gate): he goes onto
    the roster. No ceremony. Does not itself ask him."""
    state, own = _load(conn, state)
    day = int(day if day is not None else _today(conn))
    if cid not in {c["cid"] for c in agent_candidates(conn, owner_pid, state)}:
        return {"ok": False, "reason": "he cannot be taken onto the staff"}
    rec = next((a for a in _agents(state).values() if a.get("cid") == cid
                and a.get("owner_pid") == owner_pid and a.get("state") == "roster"), None)
    if rec is None:
        rec = _roster_rec(conn, state, owner_pid, cid, day, ai=_is_ai(conn, owner_pid))
    _save(conn, state, own)
    return {"ok": True, "id": rec["id"], "cid": cid, "line": f"{_name(conn, cid)} is taken onto the spy staff."}


def appoint_to_roster(conn, owner_pid, cid, day=None, state=None, *, accepted=False):
    """The roster door. An enriched keep soul must ACCEPT through 'Offer a post' once C6b has
    registered that door (the result says needs_offer); until then, and for placeholders and
    off-screen NPCs always, the formula gate answers (ruling c6a.1)."""
    state, own = _load(conn, state)
    day = int(day if day is not None else _today(conn))
    cand = next((c for c in agent_candidates(conn, owner_pid, state) if c["cid"] == cid), None)
    if cand is None:
        return {"ok": False, "reason": "he cannot be taken onto the staff"}
    if not accepted and not _is_ai(conn, owner_pid):
        if not cand["placeholder"]:
            door = _OFFER_DOOR or _default_offer_door
            try:
                asked = door(conn, owner_pid, cid, {"post": SPY_POST_KEY})
            except Exception as exc:
                print(f"[spies] offer door failed, formula answers: {exc}")
                asked = None
            if asked is not None:
                if isinstance(asked, dict) and asked.get("ok") is False and asked.get("reason"):
                    return {"ok": False, "reason": asked["reason"], "family": "spy", "cid": cid}
                return {"ok": False, "needs_offer": True, "offered": True, "family": "spy", "cid": cid,
                        "reason": "he must be offered the post",
                        "lines": list((asked or {}).get("lines") or [])}
        if not accept_formula(conn, owner_pid, cid, day):
            return {"ok": False, "refused": True, "reason": f"{cand['name']} will not take the post"}
    elif not accepted and not accept_formula(conn, owner_pid, cid, day):
        return {"ok": False, "refused": True, "reason": "he will not take the post"}
    res = appoint_from_offer(conn, owner_pid, cid, None, day, state)
    _save(conn, state, own)
    return res


# ----------------------------------------------------------------------------- suggestions & matters

def _tick_suggestions(conn, state, day, pid_player):
    """The spymaster raises a name to the lord now and then (docket card), like the marshal."""
    if not pid_player:
        return
    S = _ensure(state)
    sug = S["spy_suggestions"].setdefault(pid_player, {"open_cid": "", "raised_day": 0, "cooldown_until": 0})
    if sug.get("open_cid"):
        # bf1104-b (report 20261104-000739): a suggested soul who has since taken a council seat (or
        # any other bar agent_candidates keeps) can never be taken onto the staff - the card used to
        # stand forever with its verb enabled. No cooldown: the spymaster simply has a new name.
        if not _alive(conn, sug["open_cid"]) or sug["open_cid"] not in {
                c["cid"] for c in agent_candidates(conn, pid_player, state)}:
            sug["open_cid"] = ""
        else:
            return
    if day < int(sug.get("cooldown_until") or 0):
        return
    sm, _i, home = seat_spymaster(conn, pid_player, state, day)
    if not sm or not home:
        return
    for c in agent_candidates(conn, pid_player, state):
        if c["intrigue"] >= 10 and not c["on_roster"]:
            sug["open_cid"], sug["raised_day"] = c["cid"], int(day)
            # the name is told when the lord learns of the card, never at mint
            # (db/bearer.teach_suggested: the Known Circle must not know before the officer speaks)
            return


def matter_cards(conn, pid, today):
    """The docket cards: a spymaster's suggestion, and a finished task asking leave to go on."""
    state = _ensure(_fe()._load_state(conn))
    sm, _i, _h = seat_spymaster(conn, pid, state, today)
    cards = []
    sug = (state["spy_suggestions"].get(pid) or {})
    cid = sug.get("open_cid") or ""
    cand = None
    if cid and _alive(conn, cid):
        # bf1104-b: a read never writes, so a soul who can no longer be taken (see _tick_suggestions,
        # which retires the suggestion on the next pass) simply shows no card.
        cand = next((c for c in agent_candidates(conn, pid, state) if c["cid"] == cid), None)
    if cand is not None:
        word = ""
        try:
            from db import skills
            if skills.knows_skill(conn, pid, cid, "intrigue"):
                word = cand.get("intrigue_word") or ""
        except Exception:
            word = ""
        cards.append({"key": f"spy_suggest:{cid}", "kind": "spy_suggest", "proposer_cid": sm,
                      "subject_cid": cid, "day": int(sug.get("raised_day") or today),
                      "subject_name": cand.get("name") or "", "station": cand.get("role") or "",
                      "skill_word": word,
                      "verbs": [{"id": "appoint_spy", "label": "Take into the spy staff"},
                                {"id": "let_it_go", "label": "Let it go"}]})
    for a in sorted(_agents(state).values(), key=lambda x: x["id"]):
        if a.get("owner_pid") != pid or a.get("state") != "awaiting_orders" \
                or not a.get("awaiting_ready") or a.get("order_inst") or a.get("turned") == "open":
            continue
        g = None
        cards.append({"key": f"spy_continue:{a['id']}", "kind": "spy_continue", "proposer_cid": sm or a["cid"],
                      "agent_id": a["id"], "subject_cid": a["cid"], "target_tid": a["target_tid"],
                      "task": a.get("task") or "", "last_result": a.get("last_result") or "",
                      "day": int(today),
                      "verbs": [{"id": "spy_continue", "label": "Continue task"},
                                {"id": "spy_watch", "label": "Keep watch instead"},
                                {"id": "spy_stand_down", "label": "Call him home"}]})
    return cards


def _card_field(matter, key):
    """A card's field: the raw spy card carries it at the top level, the docket's matter dict (what
    matters.act hands over) only in `ref`. bf1104-b: reading the top level alone gave '' from the
    docket, so 'Take into the spy staff' always failed 'cannot be taken'."""
    return (matter or {}).get(key) or ((matter or {}).get("ref") or {}).get(key) or ""


def act_matter(conn, pid, matter, verb, args, today):
    state = _ensure(_fe()._load_state(conn))
    args = args or {}
    kind = (matter or {}).get("kind") or ""
    if kind == "spy_suggest":
        cid = _card_field(matter, "subject_cid")
        sug = state["spy_suggestions"].setdefault(pid, {"open_cid": "", "raised_day": 0, "cooldown_until": 0})
        if verb == "let_it_go":
            sug["open_cid"] = ""
            sug["cooldown_until"] = int(today) + SUGGEST_COOLDOWN_MIN + int(
                h01(f"spy_cool|{pid}|{today}") * (SUGGEST_COOLDOWN_MAX - SUGGEST_COOLDOWN_MIN + 1))
            _fe()._save_state(conn, state)
            return {"ok": True, "line": "You let the matter lie."}
        if verb == "appoint_spy":
            if cid != (sug.get("open_cid") or ""):
                # the card was for an earlier name (answered twice, or from another window)
                return {"ok": False, "reason": "That suggestion has passed."}
            res = appoint_to_roster(conn, pid, cid, int(today), state, accepted=bool(args.get("accepted")))
            if "cannot be taken" in str(res.get("reason") or ""):
                sug["open_cid"] = ""      # bf1104-b: never a card that can only fail
                _fe()._save_state(conn, state)
                return {**res, "reason": "He cannot be taken onto the staff now; the matter is withdrawn."}
            if res.get("ok") or res.get("refused") or res.get("offered"):
                sug["open_cid"] = ""
                sug["cooldown_until"] = int(today) + SUGGEST_COOLDOWN_MIN + int(
                    h01(f"spy_cool|{pid}|{today}") * (SUGGEST_COOLDOWN_MAX - SUGGEST_COOLDOWN_MIN + 1))
            _fe()._save_state(conn, state)
            return res
        return {"ok": False, "reason": "no such answer"}
    if kind == "spy_continue":
        aid = _card_field(matter, "agent_id")
        a = _agents(state).get(aid)
        if not a or a.get("owner_pid") != pid:
            return {"ok": False, "reason": "no such man"}
        if verb == "spy_stand_down":
            return stand_down_agent(conn, pid, aid, int(today), state=state, _save_after=True)
        task = a.get("task") or "watch" if verb == "spy_continue" else "watch"
        return order_agent(conn, pid, aid, task, int(today), task_target_cid=a.get("task_target_cid") or "",
                           task_sub=a.get("task_sub") or "", task_target=a.get("task_target") or "",
                           state=state, _save_after=True)
    return {"ok": False, "reason": "not a spy matter"}


# ----------------------------------------------------------------------------- placing & orders

def _inst_arrived(conn, iid, day):
    if not iid:
        return True
    try:
        from db import diplomacy as dp
        inst = dp.load_state(conn)["instruments"].get(iid)
    except Exception:
        return True
    if not inst:
        return True
    if inst.get("state") in ("arrived", "answered", "void"):
        return int(day) >= int(inst.get("arrived_day") or inst.get("arrive_day") or 0)
    return False


def _find_agent(state, owner_pid, key):
    ag = _agents(state)
    if key in ag and ag[key].get("owner_pid") == owner_pid:
        return ag[key]
    return next((a for a in sorted(ag.values(), key=lambda x: x["id"])
                 if a.get("owner_pid") == owner_pid and a.get("cid") == key
                 and a.get("state") == "roster"), None)


def _work_days(agent_id, task, day):
    lo, hi = TASKS[task]["days"]
    return lo + int(h01(f"spy_work|{agent_id}|{task}|{day}") * (hi - lo + 1))


def place_agent(conn, owner_pid, cid_or_agent_id, target_tid, task, day=None, *, task_target_cid="",
                task_sub="", task_target="", state=None, ai=False, g=None):
    """Send a rostered agent to the court of `target_tid` (a realm's title) with a task. The
    seated spymaster must be home (an AI ruler with none handles his own staff at intrigue 10).
    The agent rides the road, works from his arrival, and reports by carrier."""
    def no(r):
        return {"ok": False, "reason": r, "line": r}
    state, own = _load(conn, state)
    day = int(day if day is not None else _today(conn))
    if task not in TASKS:
        return no("there is no such task")
    a = _find_agent(state, owner_pid, cid_or_agent_id)
    if a is None or a.get("state") != "roster":
        return no("he is not on the staff, or is already abroad")
    sm, sm_int, home = _handler(conn, state, owner_pid, day, ai)
    if not home or not sm:
        return no("you have no spymaster at home to send him")
    g = _graph(conn, g)
    ruler = g["holder"].get(target_tid) or ""
    if not ruler or ruler == owner_pid or not g["tier"].get(target_tid):
        return no("there is no court there to send him to")
    owner_top = _top_of(g, owner_pid) or a.get("title_id") or ""
    if target_tid in _om()._subtree(g, owner_top) if owner_top else False:
        return no("that court is your own")
    if not ai:
        from db import purse
        if int(purse.balance(conn, (purse.TITLE, owner_top)) or 0) < AGENT_STIPEND:
            return no("the treasury cannot bear a month of his keep")
    if not _alive(conn, a["cid"]):
        return no("he is dead")
    from db import dungeon
    if dungeon.edge_of(conn, a["cid"]):
        return no("he is held at another's pleasure")
    home_fort = _om()._fort_of(conn, a["cid"]) or _om()._seat_fort(conn, owner_pid)
    dest_fort = _om()._seat_fort(conn, ruler)
    if not home_fort or not dest_fort or home_fort == dest_fort:
        return no("no road can be found to that court")
    if task == "kill":
        victim = task_target_cid or task_target or ruler
        if _alive(conn, victim) is False:
            return no("that man is dead")
        if victim == _player(conn) and _is_ai(conn, owner_pid) and not player_kill_gate(conn, owner_pid, victim)["ok"]:
            return no("no cause to strike at him")
    physical = (owner_pid == _player(conn))
    road = None
    if physical:
        from db import noble_travel
        road = noble_travel.start_errand(a["cid"], _name(conn, a["cid"]), home_fort, dest_fort, a["id"],
                                         host_cid=ruler)
    built = road is not None
    if road is None:
        from db import diplomacy
        road = max(1, int(diplomacy.courier_days(conn, home_fort, dest_fort) or 1))
    work = _work_days(a["id"], task, day)
    if task == "copy_book":
        copy_tgt = _norm_copy_target(task_target or task_sub or task_target_cid)
        eff_target_cid, eff_target, eff_sub = "", copy_tgt, copy_tgt
    else:
        eff_target_cid = (task_target_cid or task_target or "") if task == "kill" else (task_target_cid or "")
        eff_target, eff_sub = task_target or (eff_target_cid if task == "kill" else ""), task_sub or ""
    a.update({"state": "travelling", "target_tid": target_tid, "dest_fort": dest_fort, "home_fort": home_fort,
              "title_id": owner_top, "task": task, "task_target_cid": eff_target_cid,
              "task_target": eff_target, "task_sub": eff_sub, "started_day": day, "arrive_day": day + int(road),
              "due_day": day + int(road) + work, "home_day": 0, "road_days": int(road),
              "physical": bool(physical), "road_built": bool(built), "errand_id": a["id"] if physical else "",
              "order_inst": "", "order": {}, "stipend_d": AGENT_STIPEND, "paid_mk": _mk(day),
              "unpaid_months": 0, "last_result": "", "awaiting_ready": False, "report_id": "",
              "ai": bool(_is_ai(conn, owner_pid))})
    _save(conn, state, own)
    return {"ok": True, "id": a["id"], "arrive_day": a["arrive_day"], "due_day": a["due_day"],
            "road_days": int(road), "line": f"{_name(conn, a['cid'])} rides for the court of "
            f"{g['name'].get(target_tid, target_tid)}; the road is {int(road)} day{'s' if int(road) != 1 else ''}."}


_LIVE = [None]       # the in-memory staff state a caller holds, for the courier's locator


def _same_county(conn, owner_pid, agent, state=None):
    try:
        from db import diplomacy as dp
        here = dp.where_is(conn, owner_pid)
        return bool(here) and here == locate_agent(conn, agent["cid"], state)
    except Exception:
        return False


def _send_instrument(conn, state, kind, owner_pid, cid, payload, day):
    from db import diplomacy as dp
    _LIVE[0] = state
    try:
        inst = dp.send(conn, kind, owner_pid, cid, payload, day, to_kind="spy_agent", to_ident=cid)
    finally:
        _LIVE[0] = None
    _guard("order letters", dp.after_commit, conn, inst.get("letters") or [])
    return inst


def _apply_order(conn, state, agent, order, day):
    task = order.get("task")
    if task not in TASKS:
        return
    start = max(int(day), int(agent.get("arrive_day") or 0))
    if task == "copy_book":
        copy_tgt = _norm_copy_target(order.get("task_target") or order.get("task_sub") or order.get("task_target_cid"))
        eff_target_cid, eff_target, eff_sub = "", copy_tgt, copy_tgt
    else:
        eff_target_cid = order.get("task_target_cid") or (order.get("task_target") if task == "kill" else "") or ""
        eff_target = order.get("task_target") or ""
        eff_sub = order.get("task_sub") or ""
    agent.update({"task": task, "task_target_cid": eff_target_cid, "task_target": eff_target,
                  "task_sub": eff_sub, "last_result": "", "awaiting_ready": False,
                  "report_id": "", "order_inst": "", "order": {}, "started_day": start,
                  "due_day": start + _work_days(agent["id"], task, start)})
    if agent["state"] == "awaiting_orders":
        agent["state"] = "running"


def order_agent(conn, owner_pid, agent_id, task, day=None, *, task_target_cid="", task_sub="", task_target="",
                state=None, _save_after=False):
    """A new task for an agent abroad. It reaches him at the speed of word (an instrument by
    courier); in the same county it is immediate. Until it has come he stays as he was."""
    def no(r):
        return {"ok": False, "reason": r, "line": r}
    state, own = _load(conn, state)
    own = own or _save_after
    day = int(day if day is not None else _today(conn))
    a = _agents(state).get(agent_id)
    if not a or a.get("owner_pid") != owner_pid:
        return no("no such man")
    if a.get("state") not in ("running", "awaiting_orders", "travelling"):
        return no("he is not where an order can find him")
    if task not in TASKS:
        return no("there is no such task")
    if a.get("order_inst"):
        return no("an order to him is already on the road")
    if task == "copy_book":
        copy_tgt = _norm_copy_target(task_target or task_sub or task_target_cid)
        order = {"task": task, "task_target_cid": "", "task_target": copy_tgt, "task_sub": copy_tgt}
    else:
        k_cid = (task_target_cid or task_target or "") if task == "kill" else (task_target_cid or "")
        order = {"task": task, "task_target_cid": k_cid, "task_target": task_target or k_cid, "task_sub": task_sub or ""}
    if task == "kill":
        g = _graph(conn)
        victim = task_target_cid or task_target or g["holder"].get(a["target_tid"]) or ""
        if _alive(conn, victim) is False:
            return no("that man is dead")
        if victim == _player(conn) and _is_ai(conn, owner_pid) and not player_kill_gate(conn, owner_pid, victim)["ok"]:
            return no("no cause to strike at him")
    if a["state"] != "travelling" and _same_county(conn, owner_pid, a, state):
        _apply_order(conn, state, a, order, day)
        _save(conn, state, own)
        return {"ok": True, "instant": True, "arrive_day": day, "lines": ["He has your word at once."]}
    inst = _send_instrument(conn, state, "spy_order", owner_pid, a["cid"],
                            {"agent_id": agent_id, "task": task}, day)
    a["order_inst"], a["order"] = inst["id"], order
    _save(conn, state, own)
    return {"ok": True, "instant": False, "arrive_day": inst["arrive_day"],
            "lines": ["Your order rides to him; until it comes he is as he was."]}


def _turn_agent_home(conn, agent, day):
    back = None
    if agent.get("physical"):
        from db import noble_travel
        back = _guard("road home", noble_travel.end_errand, agent["id"], day)
    if back is None or (not agent.get("road_built") and not back):
        back = int(agent.get("road_days") or 0)
    agent.update({"state": "riding_home", "home_day": int(day) + int(back), "order_inst": "", "order": {}})


def stand_down_agent(conn, owner_pid, agent_id, day=None, *, state=None, _save_after=False):
    """Call an agent home. The word of it rides to him (spy_stand_down); in the same county he
    turns at once. He stays at the court, and catchable, until it has come."""
    def no(r):
        return {"ok": False, "reason": r, "line": r}
    state, own = _load(conn, state)
    own = own or _save_after
    day = int(day if day is not None else _today(conn))
    a = _agents(state).get(agent_id)
    if not a or a.get("owner_pid") != owner_pid:
        return no("no such man")
    if a.get("state") not in ("running", "awaiting_orders", "travelling"):
        return no("he is not abroad")
    if _same_county(conn, owner_pid, a, state):
        _turn_agent_home(conn, a, day)
        _save(conn, state, own)
        return {"ok": True, "instant": True, "home_day": a["home_day"]}
    inst = _send_instrument(conn, state, "spy_stand_down", owner_pid, a["cid"], {"agent_id": agent_id}, day)
    a["state"], a["order_inst"], a["order"] = "recalling", inst["id"], {"stand_down": True}
    _save(conn, state, own)
    return {"ok": True, "instant": False, "arrive_day": inst["arrive_day"]}


def _narrate_order(conn, inst):
    from db import diplomacy as dp
    p = inst.get("payload") or {}
    pid = dp.player_id(conn)
    who = dp.label_of(conn, pid, inst.get("to_cid"))
    label = TASKS.get(p.get("task"), {}).get("label", "his work")
    by = "You" if inst.get("from_cid") == pid else dp.label_of(conn, pid, inst.get("from_cid"))
    return f"{by} send{'' if by == 'You' else 's'} word to {who} abroad: {label.lower()}."


def _narrate_stand_down(conn, inst):
    from db import diplomacy as dp
    pid = dp.player_id(conn)
    who = dp.label_of(conn, pid, inst.get("to_cid"))
    by = "You" if inst.get("from_cid") == pid else dp.label_of(conn, pid, inst.get("from_cid"))
    return f"{by} call{'' if by == 'You' else 's'} {who} home from abroad."


def register_kinds():
    """spy_order / spy_stand_down instruments (fixed third-person narration), and the 'spy_agent'
    locator the fuse reads to find an agent on the road or at the court."""
    from db import diplomacy as dp
    dp.register_kind("spy_order", narrate=_narrate_order)
    dp.register_kind("spy_stand_down", narrate=_narrate_stand_down)
    dp.register_locator("spy_agent", lambda conn, cid: locate_agent(conn, cid, _LIVE[0]))


def locate_agent(conn, cid, state=None):
    """Where a placed agent is, for a courier's fuse: the road's county or the court's fort.
    None when he is no agent of ours (the caller falls back to LOCATED_IN)."""
    state = state if state is not None else _fe()._load_state(conn)
    a = next((x for x in sorted(_agents(state).values(), key=lambda x: x["id"])
              if x.get("cid") == cid and x.get("state") in SPY_STATES_ABROAD), None)
    if a is None:
        row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                         "RETURN l.id ORDER BY l.id", {"c": cid})
        return row[0] if row else None
    day = _today(conn)
    if a["state"] == "travelling":
        if day >= int(a.get("arrive_day") or 0):
            return a.get("dest_fort") or None
        if day <= int(a.get("started_day") or 0):
            return a.get("home_fort") or None
        frac = (day - int(a["started_day"])) / max(1, int(a.get("road_days") or 1))
        return a.get("dest_fort") if frac >= 0.5 else a.get("home_fort")
    if a["state"] == "riding_home":
        return a.get("home_fort") if day >= int(a.get("home_day") or 0) else a.get("dest_fort")
    return a.get("dest_fort") or None


def abroad_agent_cids(conn, state=None, at_fort=None):
    """Agents abroad (for noble_travel.away_cids). `at_fort`: the hall being asked about - an
    agent working AT that court is present there, not away."""
    state = state if state is not None else _fe()._load_state(conn)
    out = set()
    for a in _agents(state).values():
        if a.get("state") not in SPY_STATES_ABROAD:
            continue
        if at_fort and a.get("dest_fort") == at_fort and a.get("state") in SPY_STATES_PRESENT:
            continue
        out.add(a.get("cid"))
    out.discard(None)
    return out


# ----------------------------------------------------------------------------- informers

def informer_candidates_at(conn, target_tid, host_fort, host_ruler, state, owner_pid=""):
    """Who in the rival household might sell word, by greed, low loyalty and grievance.
    [(cid, score, station)] sorted (-score, cid); eligible at 18.0."""
    from db import household_roles as hr, temperament, deeds, plots
    ids = set(hr._fort_resident_ids(conn, host_fort)) if host_fort else set()
    ids.discard(host_ruler)
    taken = {i.get("cid") for i in _informers(state).values()
             if i.get("state") in ("sounding", "active", "paused")
             and (not owner_pid or i.get("owner_pid") == owner_pid)}
    ids -= taken
    if not ids:
        return []
    rulers = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                                        "WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": sorted(ids)})}
    today = _today(conn)
    info = {}
    for cid, dob, roles, council, ph in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND NOT coalesce(c.is_dead, false) "
                  "RETURN c.id, c.dob, c.roles, coalesce(c.council_of, ''), coalesce(c.is_placeholder, false)",
            {"ids": sorted(ids)}):
        try:
            age = (today - dob.toordinal()) / 365.25 if dob else 30
        except Exception:
            age = 30
        if age >= 16 and cid not in rulers:
            info[cid] = (list(roles or []), council)
    if not info:
        return []
    vals = temperament.values_for(conn, sorted(info))
    arrears = bool((state.get("wage_arrears") or {}).get(host_ruler))
    rivals = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:IS_RIVAL]-(h:Character {id: $h}) "
                                        "WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": sorted(info), "h": host_ruler})}
    ops = {r[0]: int(r[1] or 0) for r in _rows(
        conn, "MATCH (c:Character)-[o:OPINION_OF]->(h:Character {id: $h}) WHERE c.id IN $ids "
              "RETURN c.id, o.score", {"ids": sorted(info), "h": host_ruler})}
    wronged = set()
    try:
        for cid, kind in _rows(conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {victim_id: ''}) "
                                     "WHERE false RETURN c.id, d.kind"):
            wronged.add(cid)
    except Exception:
        pass
    wronged |= _wronged_by(conn, host_ruler, sorted(info))
    out = []
    for cid in sorted(info):
        roles, council = info[cid]
        v = vals.get(cid) or {}
        op = ops.get(cid, 0)
        score = max(0.0, v.get("greed", 0)) * 0.45 - max(0.0, v.get("honour", 0)) * 0.40
        score += max(0.0, 20 - op) * 0.70
        if op >= 45:
            score -= 25
        if arrears or cid in wronged:
            score += 25
        if cid in rivals:
            score += 20
        low = {str(r).strip().lower() for r in roles}
        if council == host_ruler or "noble" in low:
            station, need = "high", 33.0
        elif low & {"knight", "household knight", "physician", "steward", "clerk", "chaplain", "castle chaplain",
                    "captain of the guard", "advisor"} or council:
            station, need = "mid", 18.0
        else:
            station, need = "low", 18.0
        if score >= need:
            out.append((cid, round(score, 3), station))
    out.sort(key=lambda t: (-t[1], t[0]))
    return out


def _wronged_by(conn, host_ruler, cids):
    """Souls who KNOW a wrong the host did them (a deed of his with them as the victim)."""
    out = set()
    if not host_ruler or not cids:
        return out
    try:
        for (vid,) in _rows(
                conn, "MATCH (h:Character {id: $h})-[:INVOLVED_IN]->(d:Deed) WHERE d.victim_id IN $ids "
                      "AND d.severity >= 3 RETURN DISTINCT d.victim_id", {"h": host_ruler, "ids": cids}):
            out.add(vid)
    except Exception:
        pass
    return out


def _host_county_loc(conn, target_tid):
    from db import manpower
    return manpower.county_of_title(conn, target_tid)


def recruit_informer(conn, owner_pid, target_tid, day=None, state=None, *, ai=False, g=None):
    """The spymaster, who stays home, sounds out a soul in a rival household through an
    unattributed go-between: coin reaches that county's folk (never burned). He answers on the
    ready day by the contest of the spymaster's intrigue against the host court's watch."""
    def no(r):
        return {"ok": False, "reason": r, "line": r}
    state, own = _load(conn, state)
    day = int(day if day is not None else _today(conn))
    sm, sm_int, home = _handler(conn, state, owner_pid, day, ai)
    if not sm or not home:
        return no("you have no spymaster at home to send word")
    g = _graph(conn, g)
    ruler = g["holder"].get(target_tid) or ""
    if not ruler or ruler == owner_pid:
        return no("there is no court there to sound")
    host_fort = _om()._seat_fort(conn, ruler)
    home_fort = _om()._seat_fort(conn, owner_pid)
    if not host_fort or not home_fort:
        return no("no road can be found to that court")
    cands = informer_candidates_at(conn, target_tid, host_fort, ruler, state, owner_pid)
    if not cands:
        return no("none there seem willing")
    cid, score, station = cands[0]
    owner_top = _top_of(g, owner_pid)
    if not ai:
        from db import purse
        loc = _host_county_loc(conn, target_tid)
        moved = purse.transfer(conn, (purse.TITLE, owner_top), (purse.FOLK, loc), RECRUIT_OUTREACH_COST,
                               "Errands and gifts", day_ord=day) if loc else 0
        if moved < RECRUIT_OUTREACH_COST:
            return no("the treasury cannot bear the cost, or no go-between can be found")
    from db import diplomacy
    road = max(1, int(diplomacy.courier_days(conn, home_fort, host_fort) or 1))
    iid = _new_id(state, "inf", day)
    state["informers"][iid] = {
        "id": iid, "owner_pid": owner_pid, "title_id": owner_top, "cid": cid, "host_ruler": ruler,
        "target_tid": target_tid, "host_fort": host_fort, "station": station,
        "stipend_d": INFORMER_STIPEND[station], "state": "sounding", "recruited_day": 0,
        "ready_day": day + road + SOUNDING_DAYS, "paid_mk": _mk(day), "unpaid_months": 0, "deed_id": "",
        "turned": "", "turned_to": "", "turned_deed_id": "", "exposed": False, "owner_knows": True,
        "notice_id": "", "report_id": "", "ai": bool(_is_ai(conn, owner_pid)), "score": score}
    _save(conn, state, own)
    return {"ok": True, "id": iid, "ready_day": day + road + SOUNDING_DAYS,
            "line": "A go-between is sent quietly; word will come."}


def dismiss_informer(conn, owner_pid, inf_id, state=None):
    state, own = _load(conn, state)
    i = _informers(state).get(inf_id)
    if not i or i.get("owner_pid") != owner_pid or i.get("state") not in ("sounding", "active", "paused"):
        return {"ok": False, "reason": "no such informer"}
    i["state"] = "dismissed"
    _save(conn, state, own)
    return {"ok": True}


# ----------------------------------------------------------------------------- odds

def task_odds(conn, state, agent, day, g=None, cache=None, task=None):
    """{"p", "word", "over"}: the base of the task, the agent's intrigue against the host court's
    watch, the spymaster's own hand, the strain on him, a partial result's bonus. Never 100 %."""
    task = task or agent.get("task") or "watch"
    g = _graph(conn, g)
    owner = agent["owner_pid"]
    host = g["holder"].get(agent["target_tid"]) or ""
    spy_int = _skill(conn, agent["cid"], "intrigue", cache)
    host_int = host_watch_skill(conn, state, host, day, cache)
    sm, sm_int, home = _handler(conn, state, owner, day, bool(agent.get("ai")))
    span = handler_span(sm_int, home)
    _n, over = staff_overload(state, owner, span)
    bonus = float((state.get("spy_bonus") or {}).get(f"{owner}|{task}|{agent['target_tid']}") or 0.0)
    p = _clamp(TASKS[task]["base_p"] + (spy_int - host_int) * 0.025 + (sm_int - 10) * 0.008
               - 0.06 * over + bonus, 0.08, 0.88)
    if task == "copy_book":
        from db import book_espionage as be
        p = _clamp(p - float((_guard("book def", be.keep_book_defense, conn, agent["target_tid"], _copy_target_of(agent)) or {}).get("odds_penalty") or 0.0), 0.08, 0.88)
    return {"p": p, "word": _om().odds_word(p), "over": over}


def _catch_p_day(conn, state, who, day, g, cache, informer=False):
    owner = who["owner_pid"]
    host = g["holder"].get(who["target_tid"]) or ""
    spy_int = _skill(conn, who["cid"], "intrigue", cache)
    host_int = host_watch_skill(conn, state, host, day, cache)
    sm, sm_int, home = _handler(conn, state, owner, day, bool(who.get("ai")))
    _n, over = staff_overload(state, owner, handler_span(sm_int, home))
    alert = ALERT_BONUS_DAY if int((state.get("spy_alert") or {}).get(who["target_tid"], 0)) >= day else 0.0
    owner_top = _top_of(g, owner)
    if owner_top and _war_pair(conn, owner_top, who["target_tid"], g):
        alert += WAR_CATCH_BONUS
    ratio = 2.0 ** ((host_int - spy_int) / 6.0)
    if informer:
        return _clamp(INFORMER_PASSIVE_MULT * BASE_CATCH_DAY * ratio + 0.0015 * over + 0.5 * alert, 0.0005, 0.04)
    return _clamp(BASE_CATCH_DAY * ratio + 0.003 * over + alert, 0.001, 0.08)


def _act_p(conn, state, agent, day, g, cache):
    host = g["holder"].get(agent["target_tid"]) or ""
    spy_int = _skill(conn, agent["cid"], "intrigue", cache)
    host_int = host_watch_skill(conn, state, host, day, cache)
    sm, sm_int, home = _handler(conn, state, agent["owner_pid"], day, bool(agent.get("ai")))
    _n, over = staff_overload(state, agent["owner_pid"], handler_span(sm_int, home))
    alert = ALERT_BONUS_DAY if int((state.get("spy_alert") or {}).get(agent["target_tid"], 0)) >= day else 0.0
    if agent.get("task") == "copy_book":
        from db import book_espionage as be
        alert += float((_guard("book def", be.keep_book_defense, conn, agent["target_tid"], _copy_target_of(agent)) or {}).get("catch_bonus") or 0.0)
    elif agent.get("task") == "sabotage_stores" and agent.get("dest_fort"):
        from db import captain
        alert += max(0.0, (1.0 - float(_guard("watch", captain.watch_factor, conn, agent["dest_fort"]) or 1.0)) * 0.15)
    return _clamp(TASKS[agent["task"]]["act_risk"] * (2.0 ** ((host_int - spy_int) / 6.0)) + 0.03 * over + alert,
                  0.01, 0.65)


# ----------------------------------------------------------------------------- the kill gate (user 11-01)

def player_kill_gate(conn, ruler_cid, player_cid):
    """May an NPC ruler task an agent to kill the PLAYER? Only with a GRUDGE (a rivalry, or his
    regard of the player at KILL_GRUDGE_OPINION or worse) OR - user 11-01 - when he is ambitious
    or deceitful and stands in the player's line of succession. {"ok", "why"}"""
    if not ruler_cid or not player_cid or ruler_cid == player_cid:
        return {"ok": False, "why": ""}
    rival = bool(_rows(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) RETURN a.id",
                       {"a": ruler_cid, "b": player_cid}))
    if rival or _opinion(conn, ruler_cid, player_cid) <= KILL_GRUDGE_OPINION:
        return {"ok": True, "why": "grudge"}
    from db import temperament
    vals = temperament.values_of(conn, ruler_cid)
    tr = _traits(conn, ruler_cid)
    schemer = vals.get("ambition", 0) >= 25 or "ambitious" in tr or "deceitful" in tr or vals.get("honour", 0) <= -30
    if schemer:
        from db import dungeon
        _pid, tops = dungeon.player_tops(conn)
        if tops and _rows(conn, "MATCH (r:Character {id: $r})-[:HEIR_TO]->(t:TitleNode) WHERE t.id IN $t "
                                "RETURN t.id ORDER BY t.id", {"r": ruler_cid, "t": sorted(tops)}):
            return {"ok": True, "why": "succession"}
    return {"ok": False, "why": ""}


def _grudge(conn, ruler, victim):
    return bool(_rows(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) RETURN a.id",
                      {"a": ruler, "b": victim})) or _opinion(conn, ruler, victim) <= KILL_GRUDGE_OPINION


# ----------------------------------------------------------------------------- reports (via carriers)

def _recipient(conn, state, owner_pid, day):
    sm = _om().seat_holder(conn, owner_pid, "spymaster") or ""
    return sm if sm and _alive(conn, sm) else owner_pid


def _perturb(figures):
    out = dict(figures or {})
    for k in ("mil", "gold", "rmil"):
        if isinstance(out.get(k), (int, float)):
            out[k] = int(out[k] * 1.35)
    return out


def _pick_secret(conn, owner, ruler, key):
    """ONE secret of the ruler's court the owner does not yet know - PURE: nothing is learned
    here (officer_missions._spy_secret learns at once; a spy's find must ride home first)."""
    from db import deeds, secret_store
    fresh = []
    for cid in _om()._court_of(conn, ruler):
        for e in secret_store.read(conn, cid):
            did = e.get("deed_id")
            if not did:
                continue
            via = deeds.via_of(conn, owner, did)
            if via and via not in ("saw_unknown", "told_unknown", "pieced_unknown"):
                continue
            fresh.append((h01(f"spysecret|{key}|{did}"), cid, e.get("kind") or "", did))
    if not fresh:
        return None
    fresh.sort()
    _h, about, kind, did = fresh[0]
    return {"about_cid": about, "kind": kind, "deed_id": did}


_SCANDAL_WHAT = {"suborned": "a witness hushed or an alibi bought in that hall",
                 "slander": "a false tale exposed at that court",
                 "false_witness": "perjury exposed in that hall"}


def _cause_words(cause):
    c = str(cause or "").strip()
    if not c:
        return ""
    from db import war_catalog as wc
    ent = wc.CBS.get(c) or wc.CBS.get(f"cb_{c}") or (wc.CBS.get("cb_holy_war") if c == "holy" else None)
    return str(ent.get("name") or "") if ent else c.replace("cb_", "").replace("_", " ")


def _pick_scandal_deed(conn, owner, fort, key, day):
    """ONE recent court scandal (suborned/slander/false_witness, else moot judgement) at `fort`/county - PURE."""
    from db import deeds, justice_engine as je
    co = je.county_of(conn, fort) or "" if fort else ""
    rows = _rows(conn, "MATCH (d:Deed) WHERE d.kind IN $k AND NOT coalesce(d.rumour, false) "
                       "AND d.minute >= $lo AND d.minute <= $hi "
                       "AND (d.fort_id = $f OR ($co <> '' AND d.county_id = $co)) "
                       "RETURN d.id, d.kind ORDER BY d.minute DESC, d.id LIMIT 16",
                 {"k": list(_SCANDAL_WHAT) + ["judgement"], "lo": (int(day) - 90) * 1440,
                  "hi": int(day) * 1440 + 1439, "f": fort, "co": co}) if fort else []
    cands = [(0 if k in _SCANDAL_WHAT else 1, h01(f"spyscandal|{key}|{did}"), did, k)
             for did, k in rows if not deeds.via_of(conn, owner, did)]
    if not cands:
        return None
    _p, _h, did, kind = min(cands)
    return {"deed_id": did, "kind": kind, "what": _SCANDAL_WHAT.get(kind, "a doom spoken in that court")}


def _pick_plot_deed(conn, owner, fort, key):
    """ONE secret plot deed at `fort` that `owner` does not know - PURE."""
    from db import plots, deeds
    if not fort or not plots._has_plot_schema(conn):
        return ""
    fresh = []
    for p in plots.plots_at_court(conn, fort):
        for (did,) in _rows(conn, "MATCH (d:Deed) WHERE d.ref_id = $p AND d.kind IN $k "
                                  "AND NOT coalesce(d.rumour, false) RETURN d.id ORDER BY d.minute, d.id",
                            {"p": p["id"], "k": _PLOT_DEED_KINDS}):
            if not deeds.via_of(conn, owner, did):
                fresh.append((h01(f"spyplot|{key}|{did}"), did))
    fresh.sort()
    return fresh[0][1] if fresh else ""


# ----------------------------------------------------------------------------- intercepted letters
# D4 of the visits & letters epic: a letter between two NPCs has no words until the player
# READS one. A placed agent's watch can bring one home: a recent gist of the realm's
# correspondence (db/correspondence.py's ring) whose writer or recipient lives at the agent's
# court is MATERIALISED as a letter copy - a post ItemNode written by the model in the WRITER'S
# own voice (word.py's draft lane, purpose 'intercepted') - that lies nowhere until the agent's
# report has REACHED the lord, then lies in his hand: terminal ('purloined'), so nothing rides
# and nothing replies. Reading it teaches him the deeds the gist carries (post_api.read_letter).
INTERCEPT_P = 0.6                  # a successful watch finds a letter this often (keyed)
INTERCEPT_GAP_DAYS = 14            # at most one interception per agent in this span
INTERCEPT_WINDOW_DAYS = 30         # only a gist that arrived this recently is still in a courier's pouch

_INTERCEPT_FACT = {
    "condolence": "The letter condoles with its reader on a death.",
    "congratulation": "The letter congratulates its reader on a birth, a betrothal or a wedding.",
    "quarrel": "The letter takes its reader to task over a wrong done to the writer or the writer's kin.",
    "kin_away": "The writer is kin who has married away, and writes home.",
    "friendship": "The letter keeps up a friendship between the two.",
    "visit": "The letter concerns a visit the writer wishes to make.",
    "visit_proposal": "The letter proposes a visit.",
    "visit_reply": "The letter answers a proposal of a visit.",
}


def _intercept_facts(conn, entry):
    """The plain facts the model writes the copied letter from: who writes to whom, the
    kind of letter, what the gist recorded, and (for a visit) the terms. Names are plain
    (the copy names them as a letter does). DATA, never shown as written."""
    w, r = entry.get("writer") or "", entry.get("recipient") or ""
    facts = [f"{_name(conn, w)} writes to {_name(conn, r)}."]
    kind = _INTERCEPT_FACT.get(str(entry.get("reason") or ""))
    if kind:
        facts.append(kind)
    for f in (entry.get("facts") or [])[:3]:
        if str(f or "").strip():
            facts.append(f"The letter speaks of: {str(f).strip()}.")
    if entry.get("visit_id"):
        try:
            from db import visits
            v = visits.get(conn, entry["visit_id"])
            if v:
                facts.append(f"The visit: {visits.PURPOSE_WHY.get(v.get('purpose'), 'to visit')}, "
                             f"arriving {visits.date_words(v.get('arrive_day'))}, "
                             f"staying {int(v.get('stay_days') or 0)} days.")
        except Exception as exc:
            print(f"[spies] visit terms not read for the copied letter: {exc}")
    return facts


def _pick_intercept(conn, agent, host, day):
    """The gist ring entry this agent's watch could copy, or None - PURE (nothing is minted
    or marked here). Recent, not already copied, and a writer or recipient who lives at the
    agent's court (the ruler's own council, or any soul whose home fort is the agent's);
    never the lord's own mail; the newest first, the keyed die picking among the three
    newest."""
    from db import correspondence as corr
    if int(day) - int(agent.get("last_intercept_day") or -10 ** 6) < INTERCEPT_GAP_DAYS:
        return None
    pid = _player(conn)
    court = set(_om()._court_of(conn, host)) if host else set()
    fort = agent.get("dest_fort") or ""
    live = []
    for e in corr.load_state(conn)["ring"]:
        w, r = e.get("writer"), e.get("recipient")
        if not w or not r or pid in (w, r) or e.get("icpt"):
            continue
        if int(day) - int(e.get("arrived_day") or 0) > INTERCEPT_WINDOW_DAYS \
                or int(e.get("arrived_day") or 0) > int(day):
            continue
        if not (w in court or r in court
                or (fort and (corr._fort(conn, w) == fort or corr._fort(conn, r) == fort))):
            continue
        if not (_alive(conn, w) and _alive(conn, r)):
            continue
        live.append(e)
    if not live:
        return None
    live.sort(key=lambda e: (-int(e.get("arrived_day") or 0), str(e.get("id"))))
    pool = live[:3]
    pool.sort(key=lambda e: h01(f"spyicpt|{agent['id']}|{day}|{e.get('id')}"))
    return dict(pool[0])


def mint_intercept(conn, agent, entry, day):
    """Materialise the copied letter: a draft letter (writer -> its recipient) held nowhere,
    marked intercepted, whose body the MODEL writes in the writer's voice. -> the letter id,
    or '' (no model to write it, or the post refused). Under SOVEREIGN_NO_LLM nothing is
    minted: the plain marker body would ride to the recipient as a real letter."""
    from db import post_engine as pe
    from db import correspondence as corr
    if pe.no_llm():
        return ""
    draft = {"purpose": "intercepted", "facts": _intercept_facts(conn, entry),
             "deliver": "intercept"}
    sent = int(entry.get("sent_day") or day)
    lid = pe.create_letter(conn, entry["writer"], entry["recipient"], "", intent="news",
                           signed=True, origin="instrument", draft=draft,
                           sent_minute=(sent * 1440 + 540) if sent > 0 else None)
    if not lid:
        return ""
    pe._detach_item(conn, lid)          # a draft lies nowhere until it is written (and the lord has it)
    letter = pe.load_letter(conn, lid)
    if letter is not None:
        letter["intercepted"] = True
        letter["intercepted_by"] = agent["cid"]
        letter["intercept_gist"] = str(entry.get("id") or "")
        letter["intercept_released"] = False
        if entry.get("deed_ids"):
            letter["deed_ids"] = [str(d) for d in entry["deed_ids"]][:3]
        pe.save_letter(conn, letter)
    try:
        st = corr.load_state(conn)
        for e in st["ring"]:
            if e.get("id") == entry.get("id"):
                e["icpt"] = int(day)
        corr.save_state(conn, st)
    except Exception as exc:
        print(f"[spies] copied gist not marked: {exc}")
    agent["last_intercept_day"] = int(day)
    return lid


def release_intercept(conn, letter_id, pid):
    """The report that told of the copy has reached the lord (carriers._commit_knowledge):
    the copy is his now. Written, it lies in his hand at once; still with the drafter, it
    reaches his hand the moment it is written (post_engine.finish_draft). -> True when
    released."""
    from db import post_engine as pe
    letter = pe.load_letter(conn, letter_id)
    if letter is None or not letter.get("intercepted") or letter.get("intercept_released"):
        return False
    letter["intercept_released"] = True
    pe.save_letter(conn, letter)
    if letter.get("state") == "purloined" and pid:
        pe._give_to_player(conn, letter, pid, state="purloined")
    return True


def _intent_payload(conn, target_tid, level):
    from db import realm_knowledge as rk
    ent = rk.inspect_court_ambition(conn, target_tid, level)
    if not ent:
        return {"none": True, "attacker_top": target_tid} if level == "sure" else None
    return {"level": ent["level"], "attacker_top": target_tid, "target_top": ent["target_top"],
            "stage": ent["stage"], "cause": ent["cause"], "signs": list(ent["signs"])}


def _title_name(conn, tid):
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": tid}) if tid else None
    return (row[0] if row and row[0] else "") or "that realm"


def _dispatch(conn, state, owner, source_kind, source_cid, from_fort, to_fort, day, payload, subject_top="",
              kind="spy_report", false_report=False, notice=False):
    """Hand a report to the ONE pipeline. The recipient is the seated spymaster (he keeps it
    for the lord), else the lord. Returns the carriers item or None."""
    from db import carriers
    rec = _recipient(conn, state, owner, day)
    item = _guard("dispatch", carriers.dispatch_report, conn, kind=kind, source_kind=source_kind,
                  source_cid=source_cid, viewer_cid=owner, recipient_cid=rec, from_fort=from_fort,
                  to_fort=to_fort, sent_day=int(day), payload=payload, subject_top=subject_top or "",
                  false_report=false_report)
    if isinstance(item, dict) and item.get("ok") is False:
        print(f"[spies] report not sent: {item.get('reason')}")
        return None
    return item


def _agent_report(conn, state, agent, day, outcome, facts, payload=None, event="task_done"):
    pl = dict(payload or {})
    pl["facts"] = list(facts) + list(pl.get("facts") or [])
    pl["task_result"] = {"task": agent["task"], "outcome": outcome, "await_continue": event == "task_done"}
    item = _dispatch(conn, state, agent["owner_pid"], "agent", agent["cid"], agent["dest_fort"],
                     agent["home_fort"], day, pl, subject_top=agent["target_tid"],
                     false_report=agent.get("turned") == "false_reports")
    if item:
        agent["report_id"] = item["id"]
    return item


def _notice(conn, state, owner, rec, day, facts, deed_ids=(), from_fort="", subject_top=""):
    """A catch / death / defection notice for the owner, brought by his spymaster's channels."""
    sm = _recipient(conn, state, owner, day)
    src = sm if sm != owner else rec["cid"]
    item = _dispatch(conn, state, owner, "spymaster" if sm != owner else "agent", src,
                     from_fort or rec.get("dest_fort") or rec.get("host_fort") or "",
                     _om()._seat_fort(conn, owner) or rec.get("home_fort") or "", day,
                     {"facts": list(facts), "deed_ids": list(deed_ids)}, subject_top=subject_top)
    if item:
        rec["notice_id"] = item["id"]
        rec["owner_knows"] = False
    return item


# ----------------------------------------------------------------------------- per-task effects

def _county_for_unrest(conn, agent):
    from db import manpower
    if agent.get("task_sub"):
        return agent["task_sub"]
    row = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) WHERE t.tier = 'Count' "
                     "RETURN t.id", {"t": agent["target_tid"]})
    if row:
        return row[0]
    loc = manpower.county_of_title(conn, agent["target_tid"])
    row = _one(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode {id: $l}) WHERE t.tier = 'Count' "
                     "RETURN t.id ORDER BY t.id", {"l": loc}) if loc else None
    return row[0] if row else agent["target_tid"]


def _band(u, p):
    if u < p * 0.68:
        return "success"
    if u < min(0.94, p * 1.15):
        return "partial"
    return "failure"


def _tok(cid):
    from db import word
    return word.tok(cid)


SPY_SITE_P = 0.25      # a good watch abroad may turn up one working its master did not know (D11)


def _pick_site(conn, owner, host, tid, agent_id, day, state=None):
    """D11: one site in the watched county that `owner` does not know. A seeded roll (its own h01 keys,
    no rng), weighted toward what the host lord knows or works. NEVER marks it known: the carrier does."""
    if h01(f"spysite_roll|{agent_id}|{day}") >= SPY_SITE_P:
        return None
    from db import manpower, sites
    # a FOREIGN county only: any county the watched court's holder holds (else the title's own), never his master's
    counties = sites.counties_held(conn, host) if host else []
    if not counties:
        c0 = manpower.county_of_title(conn, tid)
        counties = [c0] if c0 else []
    mine = set(sites.counties_held(conn, owner))
    counties = [c for c in counties if c not in mine]
    if not counties:
        return None
    st = state if isinstance(state, dict) else _fe()._load_state(conn)
    hidden = sites.hidden_ids(conn, viewer_cid=owner, state=st)
    cands = [x for c in counties for x in sites.county_sites(conn, c) if x.get("id") in hidden]
    if not cands:
        return None
    theirs = (sites.known_ids(st, host) | sites.worked_ids(conn, st)) if host else frozenset()
    return max(cands, key=lambda x: (h01(f"spysite_pick|{agent_id}|{day}|{x['id']}")
                                     ** (1.0 / (3.0 if x["id"] in theirs else 1.0)), x["id"]))


def _do_watch(conn, state, agent, outcome, day, g, host):
    from db import realm_knowledge as rk
    tid, owner = agent["target_tid"], agent["owner_pid"]
    realm = _title_name(conn, tid)
    facts = [f"{_tok(agent['cid'])} kept watch at the court of {realm}."]
    pl = {}
    false = agent.get("turned") == "false_reports"
    if outcome == "failure":
        facts.append(f"{_tok(agent['cid'])} learned nothing of worth.")
        return facts, pl
    pl["known"] = True
    fig = rk.snapshot_figures(conn, tid)
    if false:
        fig = _perturb(fig)
    pl["figures"] = fig
    facts.append(f"{_tok(agent['cid'])} took the measure of the court: about {fig.get('mil', 0)} banners and "
                 f"{fig.get('gold', 0)} pence in the chest.")
    if outcome == "success":
        key = f"{agent['id']}|{day}"
        sec = None if false else _pick_secret(conn, owner, host, key)
        if sec:
            pl["secrets"] = [sec]
            facts.append(f"{_tok(agent['cid'])} learned a secret of {_tok(sec['about_cid'])}.")
        pd = "" if false else _pick_plot_deed(conn, owner, agent["dest_fort"], key)
        if pd:
            pl["deed_ids"] = [pd]
            facts.append(f"{_tok(agent['cid'])} learned that a plot is afoot at that court.")
        # a letter he was not meant to see: the player's own agent only (an NPC ruler's has
        # no reader), at most one per agent a fortnight; the copy's body is the MODEL's
        if not false and owner == _player(conn) \
                and h01(f"spyicpt_roll|{agent['id']}|{day}") < INTERCEPT_P:
            ent_ic = _guard("intercept", _pick_intercept, conn, agent, host, day)
            lid_ic = _guard("intercept mint", mint_intercept, conn, agent, ent_ic, day) if ent_ic else ""
            if lid_ic:
                pl["intercept"] = {"letter_id": lid_ic}
                facts.append(f"{_tok(agent['cid'])} came by a copy of a letter that passed between "
                             f"{_tok(ent_ic['writer'])} and {_tok(ent_ic['recipient'])}, and sends it on.")
        site = None if false else _guard("spy site", _pick_site, conn, owner, host, tid, agent["id"], day, state)
        if site:      # known to the master only when the report is DELIVERED (carriers._commit_knowledge)
            pl["site"] = {"id": site["id"], "day": int(day)}
            what = f"{site['ore']} mine" if site.get("ore") else str(site["kind"]).lower()
            facts.append(f"{_tok(agent['cid'])} learned of a {what} in the lands of that court.")
        if false:
            pl["intent"] = {"none": True, "attacker_top": tid}
        else:
            ent = _intent_payload(conn, tid, "sure")
            pl["intent"] = ent
            if ent.get("none"):
                facts.append(f"{_tok(agent['cid'])} saw no sign that the court is making ready for war.")
            else:
                tgt = _title_name(conn, ent["target_top"]) if ent.get("target_top") else "a foe"
                cw = _cause_words(ent.get("cause"))
                facts.append(f"The court is making ready for war against {tgt}"
                             + (f", over {cw}." if cw else "."))
    else:
        ent = None if false else _intent_payload(conn, tid, "signs")
        if ent:
            pl["intent"] = ent
            facts.append(f"There are signs the court is arming, though {_tok(agent['cid'])} could not learn against whom.")
    return facts, pl


def _do_unrest(conn, state, agent, outcome, day):
    facts = [f"{_tok(agent['cid'])} went among the people of {_title_name(conn, agent['target_tid'])}."]
    if outcome == "failure":
        facts.append("They would not listen.")
        return facts, {}
    cty = _county_for_unrest(conn, agent)
    un = state.setdefault("unrest", {})
    un[cty] = min(100, int(un.get(cty, 0)) + UNREST_STEP[outcome])
    facts.append("Unrest is stirred in the county." if outcome == "success"
                 else "Some unrest is stirred, but the agent was noticed doing it.")
    if outcome == "partial":
        state["spy_alert"][agent["target_tid"]] = int(day) + ALERT_DAYS
    return facts, {}


def _do_steal(conn, state, agent, outcome, day, host, spy_int):
    from db import book_espionage as be, deeds, finance_audit as fa, knights, purse
    tid = agent["target_tid"]
    facts = [f"{_tok(agent['cid'])} set about the chest of {_title_name(conn, tid)}."]
    if outcome == "failure":
        facts.append(f"{_tok(agent['cid'])} found no way to it.")
        return facts, {}
    have = int(purse.balance(conn, (purse.TITLE, tid)) or 0)
    amt = min(have // 12, LOOT_ROLL + 15 * spy_int)
    if outcome == "partial":
        amt //= 2
    is_player = (bool(host) and host == _player(conn)) or knights.is_player_title(conn, tid)
    moved = (be.silent_chest_take(conn, tid, agent["cid"], amt) if is_player else
             purse.transfer(conn, (purse.TITLE, tid), (purse.CHAR, agent["cid"]), amt, "Silver missing from the chest", day_ord=day)) if amt > 0 else 0
    if moved:
        agent["loot_d"] = int(agent.get("loot_d") or 0) + moved
        did = deeds.record(conn, "theft", agent["cid"], victim_id=host, minute=_minute(day), ref_id=agent["id"], teach_doers=True,
                           **({"place_id": fa.chest_room(conn, tid), "fort_id": agent.get("dest_fort") or "",
                               "facts": (f"pence:{moved}", "treasury_chest", tid)} if is_player else {}))
        if is_player:
            _guard("steal trail", be.lay_chest_theft_trail, conn, did, tid, agent["cid"], host, day,
                   fort_id=agent.get("dest_fort") or "", forced=(outcome == "partial"))
        facts.append(f"{_tok(agent['cid'])} took {moved} pence, and carries them home.")
        if outcome == "partial":
            state["spy_alert"][tid] = int(day) + ALERT_DAYS
            facts.append("The chest was found lighter, and the court is on its guard.")
    else:
        facts.append("There was nothing to be had.")
    return facts, {}


def _do_copy_book(conn, state, agent, outcome, day, g, host):
    from db import book_espionage as be, deeds
    tid, owner, ck = agent["target_tid"], agent["owner_pid"], be._norm_book_type(_copy_target_of(agent))
    lbl = "muster roll" if ck == "muster_roll" else "ledger"
    facts = [f"{_tok(agent['cid'])} sought the {lbl} of {_title_name(conn, tid)}."]
    if outcome == "failure":
        return facts + [f"{_tok(agent['cid'])} could not reach the {lbl}."], {}
    false = agent.get("turned") == "false_reports"
    fig, intent = be.book_figures(conn, tid, ck, false_report=false), be._book_intent(conn, tid, ck, false_report=false)
    pl = {"known": True, "figures": be._merged_figures(conn, owner, tid, fig, day), **({"intent": intent} if intent else {})}
    agent["copy_pending"] = {"source_tid": tid, "copy_kind": ck, "copied_day": int(day), "figures": fig, "intent": intent}
    if not false:
        deeds.record(conn, "sold_secret", agent["cid"], victim_id=host, beneficiary_ids=[owner],
                     minute=_minute(day), ref_id=agent["id"], facts=("statecraft_book", ck, tid), teach_doers=True)
    facts.append(f"{_tok(agent['cid'])} copied the {lbl} of {_title_name(conn, tid)} and sends the copy home.")
    if outcome == "partial":
        state["spy_alert"][tid] = int(day) + ALERT_DAYS
        facts.append("Something was noticed amiss in the chamber, and the court is on its guard.")
    return facts, pl


def _do_forge(conn, state, agent, outcome, day):
    facts = [f"{_tok(agent['cid'])} worked at papers touching {_title_name(conn, agent['target_tid'])}."]
    key = f"{agent['owner_pid']}|forge|{agent['target_tid']}"
    if outcome == "success":
        kind = "fabricated" if agent.get("task_sub") == "claim" else "forged"
        agent["forge_pending"] = {"target_tid": agent["target_tid"], "kind": kind}
        facts.append("The papers are done and will serve."
                     if kind == "forged" else "A claim is drawn up that will stand.")
    elif outcome == "partial":
        state["spy_bonus"][key] = 0.15
        facts.append("The work is half done; a second try would go easier.")
    else:
        facts.append("The work came to nothing.")
    return facts, {}


def _do_recruit(conn, state, agent, outcome, day, g, host):
    from db import deeds
    facts = [f"{_tok(agent['cid'])} sounded the household of {_title_name(conn, agent['target_tid'])}."]
    cands = informer_candidates_at(conn, agent["target_tid"], agent["dest_fort"], host, state, agent["owner_pid"])
    key = f"{agent['owner_pid']}|recruit_locals|{agent['target_tid']}"
    if outcome == "failure" or not cands:
        facts.append("None there seemed willing.")
        return facts, {}
    if outcome == "partial":
        state["spy_bonus"][key] = 0.15
        facts.append(f"One of the household might be won in time (a {cands[0][2]} soul).")
        return facts, {}
    top = cands[:3]
    roll = h01(f"spy_pick|{agent['id']}|{day}") * sum(max(c[1], 1.0) for c in top)
    pick = top[-1]
    for c in top:
        if roll < max(c[1], 1.0):
            pick = c
            break
        roll -= max(c[1], 1.0)
    cid, score, station = pick
    iid = _new_id(state, "inf", day)
    did = deeds.record(conn, "informer_service", cid, victim_id=host, minute=_minute(day), ref_id=iid,
                       teach_doers=True)
    state["informers"][iid] = {
        "id": iid, "owner_pid": agent["owner_pid"], "title_id": agent["title_id"], "cid": cid,
        "host_ruler": host, "target_tid": agent["target_tid"], "host_fort": agent["dest_fort"],
        "station": station, "stipend_d": INFORMER_STIPEND[station], "state": "active",
        "recruited_day": int(day), "ready_day": 0, "paid_mk": _mk(day), "unpaid_months": 0,
        "deed_id": str(did or ""), "turned": "", "turned_to": "", "turned_deed_id": "", "exposed": False,
        "owner_knows": True, "notice_id": "", "report_id": "", "ai": bool(agent.get("ai")), "score": score}
    facts.append(f"{_tok(cid)}, of that household, will now send word in secret.")
    return facts, {"deed_ids": [str(did)] if did else []}


def _kill_method(conn, cid):
    return "poison" if _skill(conn, cid, "intrigue") >= _skill(conn, cid, "martial") else "blade"


def _seat_county_loc(conn, tid, fort=""):
    from db import manpower, war_engine as we
    return (manpower.county_of_title(conn, tid) if tid else None) or (we._county_of(conn, fort) if fort else None) or ""


def _do_sabotage_stores(conn, state, agent, outcome, day, host):
    from db import captain, econ, econ_catalog as ec, finance_works as fw, war_engine as we
    tid, fort = agent["target_tid"], agent.get("dest_fort") or ""
    facts = [f"{_tok(agent['cid'])} crept into the stores of {_title_name(conn, tid)}."]
    if outcome == "failure": return facts + ["The watch kept the doors tight; nothing was burned."], {}
    wf = float(_guard("watch", captain.watch_factor, conn, fort) or 1.0) if fort else 1.0
    c_loc = _seat_county_loc(conn, tid, fort)
    built = fw.works_of(fw._county_blob(conn, c_loc))["built"] if c_loc else {}
    has_gran = ((100 if built["granary"].get("condition") is None else int(built["granary"].get("condition"))) >= fw.EFFECT_INTACT_AT) if "granary" in built else None
    frac, lost_pd, camp_hit = 0.25 * _clamp(wf, 0.4, 1.25), 0, False
    with econ.mutate(conn) as est:
        if has_gran is None and c_loc: has_gran = int(((est.get("counties") or {}).get(c_loc) or {}).get("granary") or 0) > 0
        if has_gran: frac *= 0.5
        if outcome == "partial": frac *= 0.5; state["spy_alert"][tid] = int(day) + ALERT_DAYS
        barn = dict((est.get("barns") or {}).get(fort) or {}) if fort else {}
        for gk in sorted(barn):
            want = round(float(barn[gk]) * frac, 2) if (float(barn.get(gk) or 0.0) > 0 and ec.is_food(gk)) else 0.0
            if want > 0: lost_pd += int(round(econ.barn_take(est, fort, gk, want, conn=conn) * ec.good_food_pd(gk)))
        for w in we.active_wars(conn):
            det = we._det(w.get("detail")) if w.get("status") == "raging" else {}; sg = det.get("siege") or {}
            if not sg.get("invest_day") or sg.get("fallen_day"): continue
            chg = False
            if tid in we.side_tops(w, "attacker") and ((we._hosts_of(conn, w["id"]) or {}).get("attacker") or {}).get("state") == "besieging":
                sg["atk_morale"] = round(max(0.0, float(sg.get("atk_morale", 75.0)) - (8.0 if outcome == "success" else 4.0)), 2)
                sg["camp_food_pd"] = max(0, int(round(int(sg.get("camp_food_pd") or 0) * (1.0 - frac)))); chg = camp_hit = True
            if fort and str(sg.get("target_loc") or we._county_fort(conn, sg.get("target_title") or w["goal_title"]) or "") == fort and sg.get("stage") != "town":
                sg["days_left"] = econ.barn_food_pd(est, fort) // max(1, we._siege_daily_burn(sg)[0]); chg = True
            if chg: det["siege"] = sg; conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": json.dumps(det)})
    facts.append("The castle stores and camp provisions were spoiled and fired." if camp_hit else (
                 "The castle barn's stores were spoiled and fired." if lost_pd else "The larder was already bare."))
    return facts, {}


def _do_sabotage_works(conn, state, agent, outcome, day, host):
    from db import finance_works as fw, war_engine as we
    tid, fort = agent["target_tid"], agent.get("dest_fort") or ""
    facts = [f"{_tok(agent['cid'])} moved against the military works of {_title_name(conn, tid)}."]
    if outcome == "failure": return facts + ["The yards were too well watched to fire."], {}
    sub = str(agent.get("task_sub") or "").strip().lower()
    picked = None
    _cond = lambda d: 100 if d.get("condition") is None else int(d.get("condition"))
    for cid in dict.fromkeys(x for x in (_seat_county_loc(conn, tid, fort), we._county_of(conn, fort) if fort else "") if x):
        wks = fw.works_of(fw._county_blob(conn, cid)); built = wks["built"]
        k = (sub if (sub in _SABOTAGE_WORKS and sub in built and _cond(built[sub]) > 0)
             else next((x for x in _SABOTAGE_WORKS if x in built and _cond(built[x]) >= fw.EFFECT_INTACT_AT), None)
             or next((x for x in _SABOTAGE_WORKS if x in built and _cond(built[x]) > 0), None))
        if k: picked = (cid, wks, k); break
    if not picked: return facts + ["There were no intact works to burn."], {}
    cid, wks, k = picked
    wks["built"][k]["condition"] = max(0, _cond(wks["built"][k]) - (35 if outcome == "success" else 18))
    fw._save_works(conn, cid, wks)
    if outcome == "partial": state["spy_alert"][tid] = int(day) + ALERT_DAYS
    return facts + [f"The {k.replace('_', ' ')} was fired and left badly damaged."], {}


def _do_foment_graft(conn, state, agent, outcome, day, g, host):
    from db import knights, purse
    tid, fort = agent["target_tid"], agent.get("dest_fort") or ""
    facts = [f"{_tok(agent['cid'])} worked among the clerks and bailiffs of {_title_name(conn, tid)}."]
    if outcome == "failure": return facts + ["None of the clerks would bite."], {}
    c_loc = _seat_county_loc(conn, tid, fort)
    if c_loc:
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": c_loc})
        blob = json.loads(row[0]) if (row and row[0]) else {}
        cn = min(100, int(blob.get("corruption") or 0) + (18 if outcome == "success" else 9))
        blob["corruption"], blob["corruption_x"] = cn, float(cn)
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": c_loc, "b": json.dumps(blob)})
    cty = _county_for_unrest(conn, agent); un = state.setdefault("unrest", {})
    un[cty] = min(100, int(un.get(cty, 0)) + (10 if outcome == "success" else 5))
    amt = min(int(purse.balance(conn, (purse.TITLE, tid)) or 0) // 6, 900)
    if outcome == "partial": amt //= 2; state["spy_alert"][tid] = int(day) + ALERT_DAYS
    s_tid = _top_of(g, agent["owner_pid"])
    dst = (purse.TITLE, s_tid) if s_tid else (purse.CHAR, agent["owner_pid"])
    is_player = (bool(host) and host == _player(conn)) or knights.is_player_title(conn, tid)
    if amt > 0 and is_player:
        moved = int(purse.transfer(conn, None, dst, amt, "Siphoned graft", day_ord=day) or 0)
        if moved > 0:
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = CASE WHEN coalesce(t.gold, 0) - $d < 0 THEN 0 ELSE coalesce(t.gold, 0) - $d END", {"t": tid, "d": moved})
    else:
        moved = int(purse.transfer(conn, (purse.TITLE, tid), dst, amt, "Siphoned graft", day_ord=day, partial=True) or 0) if amt > 0 else 0
    return facts + [f"Graft was stirred and {moved} pence siphoned into your chest." if moved else "Graft and unrest were stirred in the county."], {}


def _do_kill(conn, state, agent, outcome, day, g, host, pid_player):
    from db import conditions, deeds, fight, household_roles
    owner = agent["owner_pid"]
    victim = agent.get("task_target_cid") or agent.get("task_target") or host
    name_facts = [f"{_tok(agent['cid'])} was set to strike at {_tok(victim)}."] if victim else []
    if not victim or not _alive(conn, victim):
        return name_facts + ["The mark was gone."], {}, "failure"
    if household_roles.fort_of(conn, victim) != agent["dest_fort"]:
        return name_facts + ["The mark was not to be found there."], {}, "failure"
    if victim == pid_player and _is_ai(conn, owner) and not player_kill_gate(conn, owner, victim)["ok"]:
        return name_facts + ["The order was not carried out."], {}, "failure"
    if outcome == "failure":
        return name_facts + [f"{_tok(agent['cid'])} found no chance."], {}, "failure"
    now = _minute(day)
    method = _kill_method(conn, agent["cid"])
    facts = list(name_facts)
    sev = 4 if outcome == "success" else 2
    if method == "poison":
        doom = int(day) + (4 + int(h01(f"spy_doom|{agent['id']}|{day}") * 3) if outcome == "success" else 8)
        conditions.add(conn, victim, "poison", sev, now, source="sickness", detail="a sudden, violent sickness",
                       by=agent["cid"], hp_cost=50 if sev == 4 else 25, doom_day=doom)
        did = deeds.record(conn, "poison", agent["cid"], victim_id=victim, minute=now, ref_id=agent["id"],
                           teach_doers=True)
        facts.append("The cup was dosed." if outcome == "success" else "The dose was light, and may be survived.")
    elif victim == pid_player:
        state["pending_player_ambush"].append(
            {"agent_id": agent["id"], "attacker_cid": agent["cid"], "owner_pid": owner, "day": int(day),
             "surprise": "a" if outcome == "success" else ""})
        facts.append(f"{_tok(agent['cid'])} waits for a chance to come at {_tok(victim)} with steel.")
    elif outcome == "success":
        res = fight.quick(conn, [agent["cid"]], [victim], kind="steel", room_id="", now_min=now,
                          aims={agent["cid"]: "kill", victim: "defend"}, weapons={agent["cid"]: "knife"},
                          surprise="a", events_out=[], locations={})
        dead = bool(((res or {}).get("fighters") or {}).get(victim, {}).get("dead")) or not _alive(conn, victim)
        facts.append("The blow was struck." if dead else "The blow did not kill.")
    else:
        conditions.add(conn, victim, "wound", 2, now, source="blade", by=agent["cid"])
        facts.append(f"{_tok(agent['cid'])} wounded {_tok(victim)} and was seen.")
    if outcome == "partial":
        state["spy_alert"][agent["target_tid"]] = int(day) + ALERT_DAYS
    return facts, {}, outcome


_AMBUSH_DEAD_STATES = ("caught", "dead", "defected", "dismissed", "riding_home", "roster")


def _ambush_valid(conn, state, e, day, lord_fort=None):
    """A queued blade is still a blade: young enough, its man alive and FREE (not in the cells), still an
    active agent of ours at a court, and that court is the one the lord is in (a stale entry whose agent
    was arrested, recalled or left behind is dropped - he must not teleport into a room)."""
    if day - int(e.get("day") or 0) > AMBUSH_KEEP_DAYS:
        return False
    atk = e.get("attacker_cid")
    if not _alive(conn, atk):
        return False
    try:
        from db import dungeon
        if dungeon.edge_of(conn, atk):
            return False
    except Exception:
        pass
    a = _agents(state).get(e.get("agent_id") or "")
    if not a or a.get("cid") != atk or a.get("state") in _AMBUSH_DEAD_STATES:
        return False
    if lord_fort is not None and (not a.get("dest_fort") or a.get("dest_fort") != lord_fort):
        return False
    return True


def _lord_fort(conn, player_id, room_id=None):
    from db import household_roles, word
    f = None
    if room_id:
        try:
            f = word.place_of(conn, room_id)
        except Exception:
            f = None
    return f or household_roles.fort_of(conn, player_id) or ""


def ambush_waiting(conn, state=None):
    """True when a blade is queued against the lord, is still valid, and is at the court he is in (main's
    night sleep asks before it picks the wake minute). Stale entries are dropped by the pop."""
    state, _own = _load(conn, state)
    today = _today(conn)
    pid = _player(conn)
    lf = _lord_fort(conn, pid) if pid else ""
    return any(_ambush_valid(conn, state, e, today, lf) for e in state["pending_player_ambush"])


def pop_waking_ambush(conn, player_id, room_id, now_min, state=None, locations=None, events_out=None):
    """A queued blade for the PLAYER, fought when he is awake or woken in his keep (never a death
    off-screen). Called from the keep's wake/pulse hook. Returns the fight result or None."""
    state, own = _load(conn, state)
    q = state["pending_player_ambush"]
    if not q or not room_id:
        return None
    day = int(now_min) // 1440
    lf = _lord_fort(conn, player_id, room_id)
    before = len(q)
    q[:] = [e for e in q if _ambush_valid(conn, state, e, day, lf)]
    if not q:
        if before:
            _save(conn, state, own)
        return None
    from db import fight
    e = q[0]
    atk = e["attacker_cid"]
    loc_map = locations if isinstance(locations, dict) else {}
    loc_map[atk] = room_id
    try:
        res = fight.start(conn, [atk], [player_id], kind="steel", room_id=room_id, now_min=int(now_min),
                          aims={atk: "kill", player_id: "defend"}, weapons={atk: "knife"},
                          surprise=e.get("surprise") or "", locations=loc_map,
                          events_out=events_out if events_out is not None else [])
    except Exception as exc:
        res = {"ok": False, "reason": f"fight_error:{exc}"}
    if res and res.get("ok"):
        q.pop(0)
        ag = _agents(state).get(e.get("agent_id") or "")
        if ag:                                  # the blade is drawn: he is known, and no longer awaits orders
            ag["exposed"] = True
            ag["awaiting_ready"] = False
            if _alive(conn, atk):
                _turn_agent_home(conn, ag, day)
        try:
            import move_engine
            move_engine.set_npc_live(atk, room_id)
        except Exception as exc:
            print(f"[spies] set_npc_live skipped: {exc}")
    else:
        loc_map.pop(atk, None)
    _save(conn, state, own)
    return res


# ----------------------------------------------------------------------------- catching & turning

def _turn_spy(conn, state, rec, host, day, mode, informer=False):
    from db import deeds
    owner = rec["owner_pid"]
    hsm = _om().seat_holder(conn, host, "spymaster")
    did = deeds.record(conn, "spy_defected", rec["cid"], victim_id=owner, beneficiary_ids=[host],
                       minute=_minute(day), ref_id=rec["id"], teach_doers=True)
    for k in (host, hsm):
        if k:
            _guard("turn learn", deeds.learn, conn, k, did, "told", _minute(day), queue=False, feel=False)
    rec.update({"turned": mode, "turned_to": host, "turned_deed_id": str(did or "")})


def _capture_spy(conn, rec, captor_top, day):
    om = _om()
    m = {"id": rec["id"], "officer_cid": rec["cid"], "physical": bool(rec.get("physical"))}
    ok = om._capture(conn, m, captor_top, day)
    if ok:
        from db import dungeon
        st = dungeon.load_state(conn)
        pr = (st.get("p") or {}).get(rec["cid"])
        if isinstance(pr, dict) and not pr.get("liege") and rec.get("title_id"):
            pr["liege"] = rec["title_id"]          # a placed agent has no seat of his own: his lord ransoms him
            dungeon.save_state(conn, st)
    return ok


def _tiding(state, out, line):
    om = _om()
    om._push_tiding(state, line)
    out.setdefault("tidings", []).append(line)


def _tell_keep_lord(conn, pid_player, facts, day, subject_cid=""):
    """A catch inside the PLAYER's own keep reaches him by WORD - held at home by his spymaster (else his
    steward) for him to ask, a letter when he is away - never as an instant HUD notice."""
    try:
        from db import word
        seat = word.seat_of(conn, pid_player)
        spy = _om().seat_holder(conn, pid_player, "spymaster") or ""
        stw = word.steward_of(conn, seat) if seat else ""
        sender = next((c for c in (spy, stw) if c and c != pid_player and _alive(conn, c)), None)
        subs = [c for c in (sender, subject_cid) if c]
        return word.send_word(conn, facts=facts, subjects=subs, origin_id=seat, scope="auto",
                              kind="spy_caught_keep", bearer=sender, sender=sender, at_minute=_minute(day))
    except Exception as exc:
        print(f"[spies] keep catch word skipped: {exc}")
        return None


def _catch_agent(conn, state, agent, g, day, pid_player, out, cache):
    owner, tid = agent["owner_pid"], agent["target_tid"]
    host = g["holder"].get(tid) or ""
    spy_int = _skill(conn, agent["cid"], "intrigue", cache)
    sm, host_int, home = seat_spymaster(conn, host, state, day)
    host_int = host_watch_skill(conn, state, host, day, cache)
    from db import temperament
    vals = temperament.values_of(conn, agent["cid"], cache.setdefault("vals", {}) if cache is not None else None)
    tr = _traits(conn, agent["cid"])
    if home and host_int >= 10 and (vals.get("greed", 0) >= 25 or "craven" in tr or _opinion(conn, agent["cid"], owner) < 10) \
            and h01(f"spy_turn_cap|{agent['id']}|{day}") < _clamp(0.18 + (host_int - spy_int) * 0.03, 0.05, 0.55):
        mode = "double" if h01(f"spy_turn_mode|{agent['id']}|{day}") < 0.5 else "false_reports"
        _turn_spy(conn, state, agent, host, day, mode)
        return "turned"
    if int(agent.get("loot_d") or 0) > 0:
        from db import knights, purse, statecraft_books as sb
        is_pl = (bool(host) and host == pid_player) or knights.is_player_title(conn, tid)
        actual_pre = sb.actual_title_gold(conn, tid) if is_pl else 0
        book_pre = int(sb.book_balance_of(conn, tid, now_day=day, actual_d=actual_pre)["bal_d"]) if is_pl else 0
        moved = int(purse.transfer(conn, (purse.CHAR, agent["cid"]), (purse.TITLE, tid), agent["loot_d"],
                                   "Stolen silver recovered", day_ord=day, partial=True) or 0)
        if is_pl and moved > 0 and book_pre > actual_pre:
            sb.record_known_delta(conn, tid, -min(moved, book_pre - actual_pre), day_ord=day)
        agent["loot_d"] = 0
    _capture_spy(conn, agent, tid, day)
    agent["state"] = "caught"
    dk = _SABOTAGE_CATCH_DEED.get(agent.get("task") or "")
    if dk:
        from db import deeds
        did_s = deeds.record(conn, dk, agent["cid"], victim_id=host, minute=_minute(day), ref_id=agent["id"],
                             fort_id=agent.get("dest_fort") or "", county_id=_seat_county_loc(conn, tid, agent.get("dest_fort") or ""), teach_doers=True)
        for k_l in ((host, sm) if did_s else ()):
            if k_l: _guard("catch learn", deeds.learn, conn, k_l, did_s, "evidence", _minute(day), queue=False, feel=False)
    if host and host != pid_player:
        _bump(conn, host, owner, CAUGHT_OPINION)
    elif host == pid_player and pid_player:
        tr = _traits(conn, agent["cid"])
        p = NAME_PAYER_P + (NAME_PAYER_CRAVEN if "craven" in tr else 0.0) + (NAME_PAYER_BRAVE if "brave" in tr else 0.0)
        facts = [f"{_tok(agent['cid'])}, a spy, has been taken within the walls, and waits in the cells for the "
                 "lord's judgement."]
        if h01(f"spy_name|{agent['id']}|{day}") < p:     # only a confession names the hand that paid him
            facts.append(f"Under questioning {_tok(agent['cid'])} named the hand that paid for the work: "
                         f"{_title_name(conn, _top_of(g, owner)) or 'a foreign court'}.")
        _tell_keep_lord(conn, pid_player, facts, day, agent["cid"])
    realm = _title_name(conn, tid)
    _notice(conn, state, owner, agent, day,
            [f"{_tok(agent['cid'])}, whom you placed at the court of {realm}, has been taken there and is held."],
            subject_top=tid)
    return "caught"


def _catch_informer(conn, state, inf, g, day, pid_player, out, cache):
    from db import deeds
    owner, host, tid = inf["owner_pid"], inf["host_ruler"], inf["target_tid"]
    inf["state"] = "caught"
    hsm = _om().seat_holder(conn, host, "spymaster") if host else ""
    if inf.get("deed_id"):
        for k in (host, hsm):
            if k:
                _guard("informer learn", deeds.learn, conn, k, inf["deed_id"], "evidence", _minute(day),
                       queue=False, feel=False)
    tr = _traits(conn, inf["cid"])
    p = NAME_PAYER_P + (NAME_PAYER_CRAVEN if "craven" in tr else 0.0) + (NAME_PAYER_BRAVE if "brave" in tr else 0.0)
    named = h01(f"spy_name|{inf['id']}|{day}") < p
    if host and host != pid_player:
        _guard("informer capture", _capture_spy, conn, dict(inf, physical=False), tid, day)
        if named:
            _bump(conn, host, owner, NAMED_OPINION)           # a grudge - never proof, never a cause of war
    elif host == pid_player and pid_player:
        _guard("informer capture", _capture_spy, conn, dict(inf, physical=False), tid, day)
        facts = [f"{_tok(inf['cid'])} of the household has been found out selling the lord's secrets."]
        if named:
            facts.append(f"Under questioning {_tok(inf['cid'])} named the hand that paid for the work: "
                         f"{_title_name(conn, _top_of(g, owner)) or 'a foreign court'}.")
        _tell_keep_lord(conn, pid_player, facts, day, inf["cid"])
    inf["named_payer"] = bool(named)
    _notice(conn, state, owner, inf, day,
            [f"{_tok(inf['cid'])}, who sent you word from the household of {_title_name(conn, tid)}, has been "
             "found out and taken."], from_fort=inf.get("host_fort", ""), subject_top=tid)


def _defect(conn, state, rec, host, day, mode, informer=False):
    """A spy or informer changes sides. open: he serves the host now and the owner is told;
    double / false_reports: he stays in place, turned, and the owner is NOT told."""
    owner = rec["owner_pid"]
    if mode == "open":
        from db import deeds
        did = deeds.record(conn, "spy_defected", rec["cid"], victim_id=owner, beneficiary_ids=[host],
                           minute=_minute(day), ref_id=rec["id"], teach_doers=True)
        conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $h", {"c": rec["cid"], "h": host})
        if not informer and rec.get("physical"):
            from db import noble_travel
            _guard("drop errand", noble_travel.drop_errand, rec["id"])
        rec.update({"state": "defected", "turned": "open", "turned_to": host, "turned_deed_id": str(did or "")})
        _guard("host learns", deeds.learn, conn, host, did, "told", _minute(day), queue=False, feel=False)
        _notice(conn, state, owner, rec, day,
                [f"{_tok(rec['cid'])} has gone over to {_title_name(conn, rec['target_tid'])} and serves it now."],
                deed_ids=[did] if did else [], from_fort=rec.get("dest_fort") or rec.get("host_fort") or "",
                subject_top=rec["target_tid"])
    else:
        _turn_spy(conn, state, rec, host, day, mode, informer)


# ----------------------------------------------------------------------------- resolving

def _resolve_agent(conn, state, agent, g, day, pid_player, out, cache):
    due = int(agent["due_day"])
    owner, task = agent["owner_pid"], agent["task"]
    host = g["holder"].get(agent["target_tid"]) or ""
    if not host or host == owner:
        _turn_agent_home(conn, agent, day)
        return
    if h01(f"spy_act|{agent['id']}|{task}|{due}") < _act_p(conn, state, agent, day, g, cache):
        _catch_agent(conn, state, agent, g, day, pid_player, out, cache)
        return
    od = task_odds(conn, state, agent, day, g, cache)
    u = h01(f"spy_task|{agent['id']}|{task}|{due}")
    outcome = _band(u, od["p"])
    state["spy_bonus"].pop(f"{owner}|{task}|{agent['target_tid']}", None)     # a bonus serves ONE try
    if agent.get("turned") == "false_reports" and task not in ("watch", "copy_book"):
        outcome = "failure" if u < 0.5 else "partial"
        facts = [f"{_tok(agent['cid'])} reports the work done as far as it could be, with little to show."]
        pl = {}
    elif task == "watch":
        facts, pl = _do_watch(conn, state, agent, outcome, day, g, host)
    elif task == "sow_unrest":
        facts, pl = _do_unrest(conn, state, agent, outcome, day)
    elif task == "steal":
        facts, pl = _do_steal(conn, state, agent, outcome, day, host, _skill(conn, agent["cid"], "intrigue", cache))
    elif task == "forge":
        facts, pl = _do_forge(conn, state, agent, outcome, day)
    elif task == "copy_book":
        facts, pl = _do_copy_book(conn, state, agent, outcome, day, g, host)
    elif task == "recruit_locals":
        facts, pl = _do_recruit(conn, state, agent, outcome, day, g, host)
    elif task == "sabotage_stores": facts, pl = _do_sabotage_stores(conn, state, agent, outcome, day, host)
    elif task == "sabotage_works": facts, pl = _do_sabotage_works(conn, state, agent, outcome, day, host)
    elif task == "foment_graft": facts, pl = _do_foment_graft(conn, state, agent, outcome, day, g, host)
    else:
        facts, pl, outcome = _do_kill(conn, state, agent, outcome, day, g, host, pid_player)
    agent["state"], agent["last_result"], agent["awaiting_ready"] = "awaiting_orders", outcome, False
    _agent_report(conn, state, agent, day, outcome, facts, pl)
    if not agent.get("report_id"):
        agent["awaiting_ready"] = True


def _resolve_sounding(conn, state, inf, g, day, cache):
    """A remote outreach has had its answer: the spymaster's intrigue against the host watch."""
    from db import deeds
    owner, host = inf["owner_pid"], inf["host_ruler"]
    sm, sm_int, home = _handler(conn, state, owner, day, bool(inf.get("ai")))
    host_int = host_watch_skill(conn, state, host, day, cache)
    p = _clamp(0.5 + (sm_int - host_int) * 0.03, 0.1, 0.9)
    ok = bool(home) and h01(f"spy_sound|{inf['id']}|{inf['ready_day']}") < p and _alive(conn, inf["cid"])
    if ok:
        did = deeds.record(conn, "informer_service", inf["cid"], victim_id=host, minute=_minute(day),
                           ref_id=inf["id"], teach_doers=True)
        inf.update({"state": "active", "recruited_day": int(day), "deed_id": str(did or ""), "paid_mk": _mk(day)})
        facts = [f"{_tok(inf['cid'])}, of the household of {_title_name(conn, inf['target_tid'])}, will now send "
                 "word in secret."]
        pl = {"facts": facts, "deed_ids": [str(did)] if did else []}
    else:
        inf["state"] = "dismissed"
        pl = {"facts": [f"The sounding of the household of {_title_name(conn, inf['target_tid'])} came to nothing."]}
    item = _dispatch(conn, state, owner, "informer", inf["cid"], inf["host_fort"],
                     _om()._seat_fort(conn, owner) or "", day, pl, subject_top=inf["target_tid"],
                     kind="informer_report")
    if item:
        inf["report_id"] = item["id"]


def _informer_month(conn, state, inf, g, day, mk, over):
    """An active, paid informer's monthly word - thinner the more the spymaster is stretched."""
    from db import realm_knowledge as rk
    if inf.get("unpaid_months", 0) > 0:
        inf["state"] = "paused" if inf["state"] == "active" else inf["state"]
        return
    if inf["state"] == "paused":
        inf["state"] = "active"
    freq = 1.0 / (1.0 + 0.35 * over)
    if h01(f"spy_inf_rep|{inf['id']}|{mk}") >= freq:
        return
    tid, owner = inf["target_tid"], inf["owner_pid"]
    host = g["holder"].get(tid) or ""
    if not host or host == owner:
        return
    key = f"{inf['id']}|{mk}"
    fig = rk.snapshot_figures(conn, tid)
    false = inf.get("turned") == "false_reports"
    if false:
        fig = _perturb(fig)
    facts = [f"{_tok(inf['cid'])} sends word from the household of {_title_name(conn, tid)}: about "
             f"{fig.get('mil', 0)} banners and {fig.get('gold', 0)} pence in the chest."]
    pl = {"known": True, "figures": fig}
    if not false:
        if h01(f"spy_inf_sec|{key}") < 0.35:
            sec = _pick_secret(conn, owner, host, key)
            if sec:
                pl["secrets"] = [sec]
                facts.append(f"{_tok(inf['cid'])} tells of a secret of {_tok(sec['about_cid'])}.")
        if h01(f"spy_inf_plot|{key}") < 0.25:
            pd = _pick_plot_deed(conn, owner, inf["host_fort"], key)
            if pd:
                pl.setdefault("deed_ids", []).append(pd)
                facts.append(f"{_tok(inf['cid'])} tells of a plot at that court.")
        if h01(f"spy_inf_scandal|{key}") < 0.35 and (sc := _pick_scandal_deed(conn, owner, inf["host_fort"], key, day)):
            pl.setdefault("deed_ids", []).append(sc["deed_id"])
            facts.append(f"{_tok(inf['cid'])} tells of {sc['what']}.")
        ent = _intent_payload(conn, tid, "sure") if (inf.get("station") == "high" and h01(f"spy_inf_sure|{key}") < 0.55) else None
        if ent and not ent.get("none"):
            pl["intent"] = ent
            cw = _cause_words(ent.get("cause"))
            tgt = _title_name(conn, ent["target_top"]) if ent.get("target_top") else "a foe"
            facts.append(f"{_tok(inf['cid'])} learned the court is making ready for war against {tgt}" + (f", over {cw}." if cw else "."))
        elif (ent := _intent_payload(conn, tid, "signs")):
            pl["intent"] = ent
            facts.append(f"{_tok(inf['cid'])} has seen signs of arming.")
    pl["facts"] = facts
    item = _dispatch(conn, state, owner, "informer", inf["cid"], inf["host_fort"],
                     _om()._seat_fort(conn, owner) or "", day, pl, subject_top=tid, kind="informer_report",
                     false_report=false)
    if item:
        inf["report_id"] = item["id"]


def _leak_to_host(conn, state, rec, g, day):
    """A turned DOUBLE hands the host his old lord's figures, ambition and a plot at his court."""
    from db import realm_knowledge as rk
    owner, host = rec["owner_pid"], rec["turned_to"]
    otop = _top_of(g, owner)
    if not host or not otop:
        return
    fort = rec.get("dest_fort") or rec.get("host_fort") or ""
    pl = {"known": True, "figures": rk.snapshot_figures(conn, otop), "facts": [
        f"{_tok(rec['cid'])}, in secret his man, brings word of {_title_name(conn, otop)}."]}
    ent = _intent_payload(conn, otop, "sure")
    if ent:
        pl["intent"] = ent
    pd = _pick_plot_deed(conn, host, _om()._seat_fort(conn, owner), f"leak|{rec['id']}|{day}")
    if pd:
        pl["deed_ids"] = [pd]
    from db import carriers
    rcp = _om().seat_holder(conn, host, "spymaster") or host
    _guard("leak", carriers.dispatch_report, conn, kind="spy_report", source_kind="agent",
           source_cid=rec["cid"], viewer_cid=host, recipient_cid=rcp if _alive(conn, rcp) else host,
           from_fort=fort, to_fort=fort, sent_day=int(day), payload=pl, subject_top=otop)


def _monthly(conn, state, day, mk, g, pid_player, cache):
    S = _ensure(state)
    for tid in [t for t, u in S["spy_alert"].items() if int(u) < day]:
        S["spy_alert"].pop(tid, None)
    from db import temperament
    for rec, informer in ([(a, False) for a in sorted(_agents(state).values(), key=lambda x: x["id"])] +
                          [(i, True) for i in sorted(_informers(state).values(), key=lambda x: x["id"])]):
        live = rec["state"] in ("running", "awaiting_orders") if not informer else rec["state"] in ("active", "paused")
        if not live:
            continue
        owner, tid = rec["owner_pid"], rec["target_tid"]
        host = g["holder"].get(tid) or ""
        sm, sm_int, home = _handler(conn, state, owner, day, bool(rec.get("ai")))
        _n, over = staff_overload(state, owner, handler_span(sm_int, home))
        if informer:
            _informer_month(conn, state, rec, g, day, mk, over)
        if rec.get("turned") == "double" and not rec.get("exposed") and host:
            _guard("leak", _leak_to_host, conn, state, rec, g, day)
        if rec.get("turned"):
            # counter-espionage at home: the owner's spymaster, home, may spot a turned man
            if home and not rec.get("exposed") and rec["turned"] in ("double", "false_reports"):
                spy_int = _skill(conn, rec["cid"], "intrigue", cache)
                p_spot = _clamp(0.12 + (sm_int - spy_int) * 0.03 - 0.04 * over, 0.04, 0.75)
                if h01(f"spy_spot|{rec['id']}|{mk}") < p_spot:
                    rec["exposed"] = True
                    if sm:
                        from db import deeds
                        _guard("spot learn", deeds.learn, conn, sm, rec["turned_deed_id"], "evidence",
                               _minute(day), queue=False, feel=False)
                    _notice(conn, state, owner, rec, day,
                            [f"{_tok(rec['cid'])} has been found to be in the pay of "
                             f"{_title_name(conn, tid)} as well, and is not to be trusted."],
                            deed_ids=[rec["turned_deed_id"]] if rec.get("turned_deed_id") else [],
                            from_fort=_om()._seat_fort(conn, owner) or "", subject_top=tid)
                    rec["state"] = "defected"
            continue
        if not host:
            continue
        op_o, op_h = _opinion(conn, rec["cid"], owner), _opinion(conn, rec["cid"], host)
        unpaid = int(rec.get("unpaid_months") or 0)
        if not (unpaid >= 2 or op_o <= -25 or (op_h >= 35 and op_o < 15)):
            continue
        p_turn = _clamp(0.08 + 0.06 * unpaid + max(0, -op_o - 15) * 0.005, 0.04, 0.45)
        if h01(f"spy_defect|{rec['id']}|{mk}") >= p_turn:
            continue
        vals = temperament.values_of(conn, rec["cid"], cache.setdefault("vals", {}))
        tr = _traits(conn, rec["cid"])
        honest = vals.get("honour", 0) >= 10 or bool(tr & {"honest", "brave", "bold"}) and not tr & {"deceitful", "greedy"}
        if honest:
            mode = "open"
        else:
            mode = "double" if h01(f"spy_turn_mode|{rec['id']}|{mk}") < 0.5 else "false_reports"
        _defect(conn, state, rec, host, day, mode, informer)


def _sync_reports(conn, state, day):
    """Learn from carriers what has been delivered; the effects that wait on DELIVERY happen
    here: the continue-prompt unlocks, the stolen silver reaches the chest, a forged claim is
    minted, a catch/defection notice becomes known to the lord."""
    from db import carriers, purse
    om = _om()
    for a in sorted(_agents(state).values(), key=lambda x: x["id"]):
        rid = a.get("report_id")
        if rid:
            it = carriers.get(conn, rid)
            st = (it or {}).get("state", "void")
            # the silver reaches the chest only when the report is really DELIVERED (read or heard):
            # a letter still on the road or a report staged for "Hear his news" brings no coin yet
            if it is not None and st == "committed" and int(a.get("loot_d") or 0) > 0 and a.get("state") not in ("caught", "dead"):
                moved = purse.transfer(conn, (purse.CHAR, a["cid"]), (purse.TITLE, a["title_id"]), a["loot_d"],
                                       "Silver brought home", day_ord=day, partial=True)
                a["loot_d"] = max(0, int(a["loot_d"]) - moved)
            if st in ("committed", "void"):
                fp = a.get("forge_pending")
                if fp and st == "committed":
                    om._mint_claim(conn, a["owner_pid"], fp["target_tid"], fp["kind"], day)
                a["forge_pending"] = None
                cp = a.get("copy_pending")
                if cp and st == "committed":
                    from db import book_espionage as be
                    _guard("mint copy", be.mint_rival_copy, conn, a["owner_pid"], cp["source_tid"], cp["copy_kind"], cp.get("figures") or {}, cp.get("copied_day", day), via="spy", intent=cp.get("intent"))
                a["copy_pending"] = None
                a["awaiting_ready"] = True
        nid = a.get("notice_id")
        if nid and not a.get("owner_knows"):
            it = carriers.get(conn, nid)
            if it is None or it.get("state") in ("committed", "void"):
                a["owner_knows"] = True
    for i in _informers(state).values():
        nid = i.get("notice_id")
        if nid and not i.get("owner_knows"):
            it = carriers.get(conn, nid)
            if it is None or it.get("state") in ("committed", "void"):
                i["owner_knows"] = True
    from db import book_espionage as be
    _guard("sync book copies", be.sync_delivered_copies, conn, day)


def _alive_sweep(conn, state, day, out):
    ids = sorted({r["cid"] for r in list(_agents(state).values()) + list(_informers(state).values())
                  if r.get("state") not in ("caught", "dead", "defected", "dismissed", "roster")})
    if not ids:
        return
    live = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND NOT coalesce(c.is_dead, false) "
                                      "RETURN c.id", {"ids": ids})}
    for cid in ids:
        if cid not in live:
            on_character_death(conn, cid, state, day)


def on_character_death(conn, dead_cid, state=None, day=None, new_player_cid=None):
    """A soul died: an agent or informer of ours is marked dead (no more stipend, no errand), the
    owner is told by courier (never omnisciently); if the dead is the lord and an heir takes his
    seat, the staff passes to him."""
    state, own = _load(conn, state)
    day = int(day if day is not None else _today(conn))
    for rec in list(_agents(state).values()) + list(_informers(state).values()):
        if rec.get("cid") == dead_cid and rec.get("state") not in ("caught", "dead", "defected", "dismissed"):
            was_abroad = (rec.get("state") in SPY_STATES_ABROAD and rec.get("state") != "roster") \
                or bool(rec.get("host_fort"))
            if rec.get("physical"):
                from db import noble_travel
                _guard("drop errand", noble_travel.drop_errand, rec["id"])
            rec["state"] = "dead"
            if was_abroad and rec.get("owner_pid") and _alive(conn, rec["owner_pid"]):
                _notice(conn, state, rec["owner_pid"], rec, day,
                        [f"{_tok(dead_cid)}, whom you sent to {_title_name(conn, rec.get('target_tid', ''))}, is dead."],
                        subject_top=rec.get("target_tid", ""))
    for pid, sug in list(state["spy_suggestions"].items()):
        if sug.get("open_cid") == dead_cid:
            sug["open_cid"] = ""
    if new_player_cid:
        _pass_staff(state, dead_cid, new_player_cid)
    _save(conn, state, own)


def _pass_staff(state, old_pid, new_pid):
    """The one door by which a player's staff (agents, informers, the spymaster's suggestions, pending
    ambushes) passes to the next player - a death's heir or a deposed lord's successor."""
    for rec in list(_agents(state).values()) + list(_informers(state).values()):
        if rec.get("owner_pid") == old_pid:
            rec["owner_pid"] = new_pid
    if old_pid in state["spy_suggestions"]:
        state["spy_suggestions"][new_pid] = state["spy_suggestions"].pop(old_pid)
    for e in state["pending_player_ambush"]:
        if e.get("owner_pid") == old_pid:
            e["owner_pid"] = new_pid


def on_player_changed(conn, old_pid, new_pid, day=None):
    """The player was DEPOSED, or the succession screen's pick moved play to another ruler: his staff passes to
    the new player exactly as a dead player's does. His own agents/informers (cid == old_pid) are untouched - he
    is no corpse. With no new player (the deposition ends the game) the staff is dismissed as on a death: nobody
    pays them, no errand rides. Idempotent: a second call finds nothing left under old_pid."""
    if not old_pid or old_pid == new_pid:
        return
    state, own = _load(conn, None)
    recs = list(_agents(state).values()) + list(_informers(state).values())
    if not new_pid:
        for rec in recs:
            if rec.get("owner_pid") == old_pid and rec.get("state") not in ("caught", "dead", "defected", "dismissed"):
                if rec.get("physical"):
                    from db import noble_travel
                    _guard("drop errand", noble_travel.drop_errand, rec["id"])
                rec["state"] = "dismissed"
        state["spy_suggestions"].pop(old_pid, None)
        state["pending_player_ambush"] = [e for e in state["pending_player_ambush"] if e.get("owner_pid") != old_pid]
        _save(conn, state, own)
        return
    _pass_staff(state, old_pid, new_pid)
    # A dead lord's heir takes the same seat, so the staff's title still matches; a deposed lord's successor holds
    # ANOTHER seat (the lost one went to the claimant), and month_lines bills by owner AND title - so the passed
    # staff serve the new player's own top title from now on. The new player was an NPC ruler before: any staff he
    # already kept ran as ai (never billed, never in the player's reports) - they are the player's now (ai off);
    # an agent's home is his new seat; and nobody of his spies on the player's own title.
    try:
        g = _graph(conn)
        top = _top_of(g, new_pid)
        seat = _om()._seat_fort(conn, new_pid) or ""
        if top:
            for rec in list(_agents(state).values()) + list(_informers(state).values()):
                if rec.get("owner_pid") != new_pid:
                    continue
                rec["ai"] = False
                rec["title_id"] = top
                if seat and "dest_fort" in rec:          # an AgentRec (informers carry no home_fort)
                    rec["home_fort"] = seat
                if rec.get("target_tid") == top and rec.get("state") not in ("caught", "dead", "defected", "dismissed"):
                    if rec.get("physical"):
                        from db import noble_travel
                        _guard("drop errand", noble_travel.drop_errand, rec["id"])
                    if "dest_fort" in rec:
                        rec.update({"state": "roster", "target_tid": "", "dest_fort": ""})
                    else:
                        rec["state"] = "dismissed"
    except Exception as exc:
        print(f"[spy_staff] staff not moved to the new seat: {exc}")
    _save(conn, state, own)


# ----------------------------------------------------------------------------- the daily step

def daily_step(conn, state, day, pid_player="", out=None):
    """One day of the staff (and, after a gap, every day of the gap in order: N single days equal
    one N-day jump). Mutates `state`; the caller saves it. Cheap when there is no staff."""
    out = out if out is not None else {"tidings": [], "events": []}
    day = int(day)
    S = _ensure(state)
    last = S.get("spy_last_day")
    if last is not None and int(last) >= day:
        return out
    days = [day] if last is None else list(range(int(last) + 1, day + 1)[:400])
    if len(days) == 400:
        days = [day]
    pid_player = pid_player or _player(conn)
    for d in days:
        _step_day(conn, state, d, pid_player, out)
    S["spy_last_day"] = day
    return out


def _step_day(conn, state, day, pid_player, out):
    S = state
    g = None
    cache = {}
    mk = _mk(day)
    if not S["spy_agents"] and not S["informers"] and not S["pending_player_ambush"]:
        # no staff: only the spymaster's weekly suggestion (and the month cursor) to keep
        if int(S.get("spy_month") or 0) < mk:
            S["spy_month"] = mk
        if int(day) % 7 == 0:
            _guard("suggestions", _tick_suggestions, conn, state, day, pid_player)
        return
    _alive_sweep(conn, state, day, out)
    _sync_reports(conn, state, day)
    live_agents = sorted((a for a in _agents(state).values()
                          if a.get("state") in ("travelling", "running", "awaiting_orders", "recalling",
                                                "riding_home")), key=lambda x: x["id"])
    sounding = sorted((i for i in _informers(state).values() if i.get("state") == "sounding"
                       and int(i.get("ready_day") or 0) <= day), key=lambda x: x["id"])
    watchers = sorted((i for i in _informers(state).values() if i.get("state") == "active"), key=lambda x: x["id"])
    if live_agents or sounding or watchers:
        g = _graph(conn)
    for a in live_agents:
        st = a["state"]
        if st == "riding_home":
            if day >= int(a.get("home_day") or 0):
                a.update({"state": "roster", "task": "", "target_tid": "", "dest_fort": "", "awaiting_ready": False})
                _sync_reports(conn, state, day)
            continue
        if st == "recalling":
            if _inst_arrived(conn, a.get("order_inst"), day):
                _turn_agent_home(conn, a, day)
            else:
                _catch_roll(conn, state, a, g, day, pid_player, out, cache)
            continue
        if st == "travelling":
            if day >= int(a["arrive_day"]):
                a["state"] = "running"
                if a.get("physical") and not a.get("road_built"):
                    from db import noble_travel
                    _guard("open stay", noble_travel.open_errand_stay, a["cid"], _name(conn, a["cid"]),
                           a.get("home_fort"), a.get("dest_fort"), a["id"], day,
                           host_cid=g["holder"].get(a["target_tid"]) or "")
            else:
                continue
        if a.get("order_inst") and a.get("order") and not a["order"].get("stand_down") \
                and _inst_arrived(conn, a["order_inst"], day):
            _apply_order(conn, state, a, a["order"], day)
        if a["state"] == "running" and day >= int(a["due_day"]) and a.get("task"):
            _resolve_agent(conn, state, a, g, day, pid_player, out, cache)
            continue
        if a["state"] in ("running", "awaiting_orders"):
            _catch_roll(conn, state, a, g, day, pid_player, out, cache)
    for i in sounding:
        _resolve_sounding(conn, state, i, g, day, cache)
    for i in watchers:
        if i["state"] != "active":
            continue
        host = g["holder"].get(i["target_tid"]) or ""
        if not host or host == i["owner_pid"]:
            i["state"] = "dismissed"
            continue
        if not i.get("turned") and h01(f"spy_inf_catch|{i['id']}|{day}") < _catch_p_day(
                conn, state, i, day, g, cache, informer=True):
            _catch_informer(conn, state, i, g, day, pid_player, out, cache)
    if int(S.get("spy_month") or 0) < mk:
        first = not S.get("spy_month")
        S["spy_month"] = mk
        if not first:
            g = g or _graph(conn)
            _guard("monthly spies", _monthly, conn, state, day, mk, g, pid_player, cache)
    _guard("suggestions", _tick_suggestions, conn, state, day, pid_player)
    _sync_reports(conn, state, day)


def _catch_roll(conn, state, a, g, day, pid_player, out, cache):
    if a.get("turned"):
        return                         # the host's spymaster does not arrest his own double
    if h01(f"spy_catch|{a['id']}|{day}") < _catch_p_day(conn, state, a, day, g, cache):
        _catch_agent(conn, state, a, g, day, pid_player, out, cache)


# ----------------------------------------------------------------------------- money

def month_lines(conn, state, holder_cid, tid):
    """The 'missions' waterfall lines of the player's covert staff for one title: informers in
    rival halls and agents abroad. Their stipends reach THEM through informer_payees (never the
    wage book, never 'payees', never 'folk'). -> (lines, total)"""
    state = _ensure(state)
    infs = sorted((i for i in _informers(state).values() if i.get("owner_pid") == holder_cid
                   and i.get("title_id") == tid and i.get("state") == "active" and not i.get("ai")),
                  key=lambda x: x["id"])
    ags = sorted((a for a in _agents(state).values() if a.get("owner_pid") == holder_cid
                  and a.get("title_id") == tid and a.get("state") in SPY_STATES_ABROAD and not a.get("ai")),
                 key=lambda x: x["id"])
    lines, total = [], 0
    if infs:
        pay = {}
        for i in infs:
            pay[i["cid"]] = pay.get(i["cid"], 0) + int(i["stipend_d"])
        amt = sum(pay.values())
        lines.append({"label": f"Informers - {len(infs)} in rival halls", "amount": -amt, "step": "missions",
                      "informer_payees": pay, "spy_kind": "informer"})
        total += amt
    if ags:
        pay = {}
        for a in ags:
            pay[a["cid"]] = pay.get(a["cid"], 0) + int(a["stipend_d"])
        amt = sum(pay.values())
        lines.append({"label": f"Spy agents - {len(ags)} abroad", "amount": -amt, "step": "missions",
                      "informer_payees": pay, "spy_kind": "agent"})
        total += amt
    return lines, total


def _recs_for(state, cid):
    return [r for r in list(_agents(state).values()) + list(_informers(state).values()) if r.get("cid") == cid
            and r.get("state") in ("active", "paused") + SPY_STATES_ABROAD]


def settle_payees_line(conn, state, src, pay, mkey_w, module_stmts, credits_out):
    """Settle one covert line's `pay` pence over its living payees (sorted by cid). Each
    credit is a module statement (debit == credit). Returns the REFUND (pence a dead payee
    could not take) so finance_engine returns it to gold_delta: sum(credited) == pay - refund."""
    payees = dict(src.get("informer_payees") or {})
    if not payees:
        return int(pay)
    ids = sorted(payees)
    live = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND NOT coalesce(c.is_dead, false) "
                                      "RETURN c.id", {"ids": ids})}
    rem = int(pay)
    for cid in ids:
        recs = _recs_for(state, cid)
        due = int(payees[cid])
        if cid not in live:
            continue
        give = min(rem, due)
        if give > 0:
            module_stmts.append(("MATCH (c:Character {id: $c}) SET c.gold = coalesce(c.gold, 0) + $p",
                                 {"c": cid, "p": give}))
            credits_out[cid] = credits_out.get(cid, 0) + give
            rem -= give
        for r in recs:
            if give >= due:
                r["paid_mk"], r["unpaid_months"] = mkey_w, 0
            else:
                r["unpaid_months"] = int(r.get("unpaid_months") or 0) + 1
    return rem


def settle_npc_stipends(conn, state, titles, by_holder, gold_delta, mkey, module_stmts, pool_pay_fn,
                        credit_stmt_fn):
    """The AI rulers' covert wages out of their pooled purse (ruler_ai's _pool_pay), each credited
    to a living payee; an instalment the purse cannot meet is arrears (agents defect, informers
    fall silent). No module_stmts (a probe): nothing is paid or marked."""
    if module_stmts is None:
        return
    state = _ensure(state)
    all_recs = [r for r in list(_agents(state).values()) + list(_informers(state).values())
                if r.get("owner_pid") in by_holder and r.get("ai")
                and r.get("state") in ("active", "paused") + SPY_STATES_ABROAD
                and str(r.get("paid_mk") or "") != str(mkey)]
    if not all_recs:
        return
    all_cids = sorted({r["cid"] for r in all_recs if r.get("cid")})
    live = ({x[0] for x in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND NOT coalesce(c.is_dead, false) "
                                       "RETURN c.id", {"ids": all_cids})} if all_cids else set())
    by_owner = {}
    for r in all_recs:
        by_owner.setdefault(r["owner_pid"], []).append(r)
    for owner in sorted(by_owner):
        held = sorted(by_holder[owner], key=lambda x: x["id"])
        top = max(held, key=lambda x: ({"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}.get(x.get("tier"), 0),
                                       x["id"]))["id"]
        payers = [top] + [x["id"] for x in held if x["id"] != top]
        for r in sorted(by_owner[owner], key=lambda x: x["id"]):
            if r["cid"] not in live:
                continue
            due = int(r.get("stipend_d") or AGENT_STIPEND)
            taken = pool_pay_fn(titles, gold_delta, payers, due)
            if taken:
                module_stmts.append(credit_stmt_fn(r["cid"], due))
                r["paid_mk"], r["unpaid_months"] = mkey, 0
            else:
                r["unpaid_months"] = int(r.get("unpaid_months") or 0) + 1
                r["paid_mk"] = mkey


# ----------------------------------------------------------------------------- the AI

def _war_kill_target(conn, host, dest_fort, ruler, mk, pid_player):
    """Pick an enemy Marshal, Captain, Castellan, or top martial knight at dest_fort, else ruler."""
    from db import captain, household_roles as hr
    if not host or not dest_fort: return ""
    ban = {host, ruler, pid_player}
    officers = list(dict.fromkeys(
        c for c in (_om().seat_holder(conn, host, "marshal"), _guard("cap", captain.captain_of, conn, dest_fort),
                    _om().seat_holder(conn, host, "castellan"))
        if c and c not in ban and _alive(conn, c) and hr.fort_of(conn, c) == dest_fort))
    res_ids = sorted(hr._fort_resident_ids(conn, dest_fort) - ban - set(officers))
    kn = []
    for cid, roles, m in (_rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND NOT coalesce(c.is_dead, false) RETURN c.id, c.roles, coalesce(c.martial, 0) ORDER BY c.id", {"ids": res_ids}) if res_ids else ()):
        rl = " ".join(str(r).lower() for r in (roles or ()))
        if hr.fort_of(conn, cid) != dest_fort: continue
        if "castellan" in rl and cid not in officers: officers.append(cid)
        elif "knight" in rl: kn.append((-int(m or 0), cid))
    if kn: officers.append(min(kn)[1])
    if officers: return officers[int(h01(f"ai_war_kill|{ruler}|{host}|{mk}") * len(officers)) % len(officers)]
    return host if (host != pid_player or player_kill_gate(conn, ruler, host)["ok"]) else ""


def _ai_targets(conn, g, ruler, pid_player, ws):
    near = [t for t in (_top_of(g, r) for r in _om()._neighbours(g, ruler)) if t]
    top, amb, foes = _top_of(g, ruler), None, set()
    try:
        from db import war_engine as we
        amb = we.ambition_of(ws, top)
        for w in we.active_wars(conn):
            if w.get("status") in ("herald", "raging"):
                if top in we.side_tops(w, "attacker"): foes.add(w["defender_title"])
                elif top in we.side_tops(w, "defender"): foes.add(w["attacker_title"])
    except Exception: pass
    out = []
    for t in sorted(set(near) | foes | ({amb["target_top"]} if amb and amb.get("target_top") else set())):
        if not t or t == top or not g["holder"].get(t): continue
        wt = 4.0 if t in foes else (3.0 if (amb and amb.get("target_top") == t) else 1.0)
        out.append((t, max(wt, 1.5) if (pid_player and g["holder"].get(t) == pid_player) else wt))
    return out, amb


def _ai_task(conn, ruler, tid, g, amb, state, day, mk, vals, pid_player):
    host = g["holder"].get(tid) or ""
    at_war, has_amb = _war_pair(conn, _top_of(g, ruler), tid, g), bool(amb and amb.get("target_top") == tid)
    w = {"watch": 1.0}
    if at_war or has_amb:
        w.update({"sabotage_stores": 1.6 if at_war else 1.0, "sabotage_works": 1.5 if at_war else 1.1, "foment_graft": 1.4 if at_war else 0.9})
        if has_amb: w.update({"forge": 1.2, "sow_unrest": 1.0, "copy_book": 0.7})
    elif host == pid_player: w["copy_book"] = 0.45
    if vals.get("greed", 0) > 20: w["steal"] = 0.6 + vals["greed"] / 200.0
    if not any(i.get("owner_pid") == ruler and i.get("target_tid") == tid and i.get("state") in ("sounding", "active") for i in _informers(state).values()):
        w["recruit_locals"] = 0.8
    if host and (at_war or has_amb) and _war_kill_target(conn, host, _om()._seat_fort(conn, host) or "", ruler, mk, pid_player):
        w["kill"] = 0.85 if at_war else 0.45
    elif host and (_grudge(conn, ruler, host) or (host == pid_player and player_kill_gate(conn, ruler, host)["ok"])):
        w["kill"] = 0.25 + max(0, vals.get("ambition", 0)) / 300.0
    roll = h01(f"ai_spy_task|{ruler}|{tid}|{mk}") * sum(w.values())
    for k in sorted(w):
        if roll < w[k]: return k
        roll -= w[k]
    return "watch"


def ai_month(conn, state, day, pid_player):
    """The AI rulers' staffs for the month, behind a monotonic month key: orders to finished agents,
    new placements and soundings by temperament and the war ambition. AI_SPY_CAP new moves a month,
    world-wide. Rulers respect their handler span (rarely beyond it)."""
    S = _ensure(state)
    mk = _mk(day)
    if int(S.get("spy_ai_month") or 0) >= mk:
        return 0
    S["spy_ai_month"] = mk
    from db import temperament, war_engine as we
    g = _graph(conn)
    ws = _guard("war state", we._load_state, conn) or {}
    rulers = sorted({r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') <> '' AND NOT coalesce(c.is_dead, false) "
              "RETURN DISTINCT c.council_of")})
    held = set(g["holder"].values())
    rulers = [r for r in rulers if r and r != pid_player and r in held]
    rulers.sort(key=lambda r: h01(f"ai_spy_order|{r}|{mk}"))
    cache, started = {}, 0
    for ruler in rulers:
        if started >= AI_SPY_CAP:
            break
        top = _top_of(g, ruler)
        if not top:
            continue
        vals = temperament.values_of(conn, ruler, cache)
        sm, sm_int, home = _handler(conn, state, ruler, day, True)
        if not home:
            continue
        span = handler_span(sm_int, home)
        # 1) orders to agents whose word has come home
        for a in sorted((x for x in _agents(state).values() if x.get("owner_pid") == ruler
                         and x.get("state") == "awaiting_orders" and x.get("awaiting_ready")
                         and not x.get("order_inst")), key=lambda x: x["id"]):
            if h01(f"ai_spy_next|{a['id']}|{mk}") < 0.55 and not a.get("exposed"):
                nxt = a["task"] if a["task"] in ("watch", "sow_unrest", "sabotage_stores", "sabotage_works", "foment_graft") else "watch"
                order_agent(conn, ruler, a["id"], nxt, day, state=state)
            else:
                stand_down_agent(conn, ruler, a["id"], day, state=state)
        if h01(f"ai_spy_act|{ruler}|{mk}") >= AI_RULER_P:
            continue
        n_active, _over = staff_overload(state, ruler, span)
        extra = 1 if (vals.get("ambition", 0) > 40 or vals.get("vengefulness", 0) > 40) else 0
        if n_active >= span + (1 if extra and h01(f"ai_spy_span|{ruler}|{mk}") < 0.3 else 0):
            continue
        if int(g["gold"].get(top) or 0) < 6 * AGENT_STIPEND:
            continue
        targets, amb = _ai_targets(conn, g, ruler, pid_player, ws)
        targets = [(t, w) for t, w in targets if t]
        if not targets:
            continue
        total = sum(w for _t, w in targets)
        roll, tid = h01(f"ai_spy_tgt|{ruler}|{mk}") * total, targets[-1][0]
        for t, w in targets:
            if roll < w:
                tid = t
                break
            roll -= w
        task = _ai_task(conn, ruler, tid, g, amb, state, day, mk, vals, pid_player)
        if h01(f"ai_spy_kind|{ruler}|{mk}") < 0.3 and task not in ("kill", "sabotage_stores", "sabotage_works", "foment_graft"):
            if recruit_informer(conn, ruler, tid, day, state, ai=True, g=g).get("ok"):
                started += 1
            continue
        rec = next((a for a in sorted(_agents(state).values(), key=lambda x: x["id"])
                    if a.get("owner_pid") == ruler and a.get("state") == "roster"), None)
        if rec is None:
            cands = [c for c in agent_candidates(conn, ruler, state) if c["intrigue"] >= 6 and not c["on_roster"]]
            cands.sort(key=lambda c: (h01(f"ai_spy_pick|{ruler}|{c['cid']}|{mk}") - c["intrigue"] / 40.0, c["cid"]))
            for c in cands[:3]:
                if accept_formula(conn, ruler, c["cid"], day):
                    appoint_from_offer(conn, ruler, c["cid"], None, day, state)
                    rec = next((a for a in _agents(state).values() if a["cid"] == c["cid"]
                                and a.get("state") == "roster"), None)
                    break
        if rec is None:
            continue
        sub = ("muster_roll" if (amb and amb.get("target_top") == tid) else "ledger") if task == "copy_book" else ""
        host = g["holder"].get(tid) or ""
        kill_cid = _war_kill_target(conn, host, _om()._seat_fort(conn, host) or "", ruler, mk, pid_player) if task == "kill" else ""
        if task == "kill" and not kill_cid:
            continue
        r = place_agent(conn, ruler, rec["id"], tid, task, day, state=state, ai=True, g=g,
                        task_target_cid=kill_cid, task_sub=sub)
        if r.get("ok"):
            started += 1
    return started


# ----------------------------------------------------------------------------- the view

def spymaster_prompt_facts(conn, state, npc_cid, today):
    """Plain fact lines for the spymaster's turn (c6_opus_text section 2), each dropped when empty."""
    state = _ensure(state if state is not None else _fe()._load_state(conn))
    owner = row[0] if (row := _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')",
                                   {"c": npc_cid})) else ""
    if not owner:
        return []
    from db import carriers
    lines = []
    if carriers.held_by(conn, npc_cid, owner):
        lines.append("You hold reports from abroad that the lord has not yet asked to hear.")
    ags = [a for a in _agents(state).values() if a.get("owner_pid") == owner
           and a.get("state") in SPY_STATES_ACTIVE]
    infs = [i for i in _informers(state).values() if i.get("owner_pid") == owner and i.get("state") == "active"]
    _sm, sm_int, home = seat_spymaster(conn, owner, state, today)
    _n, over = staff_overload(state, owner, handler_span(sm_int, home))
    a_w = _words(len(ags), "one agent abroad", "{n} agents abroad", "no agent abroad")
    i_w = _words(len(infs), "one informer", "{n} informers", "no informer")
    strain = " - more than one man can keep a watch over" if over > 0 else ""
    lines.append(f"You keep {a_w} and {i_w}{strain}.")
    for a in sorted(_agents(state).values(), key=lambda x: x["id"]):
        if a.get("owner_pid") == owner and a.get("state") == "caught" and a.get("owner_knows"):
            lines.append(f"{_name(conn, a['cid'])}, who works for you, has been taken at "
                         f"{_title_name(conn, a['target_tid'])}.")
    for r in sorted(list(_agents(state).values()) + list(_informers(state).values()), key=lambda x: x["id"]):
        if r.get("owner_pid") == owner and r.get("exposed"):
            lines.append(f"You have cause to think {_name(conn, r['cid'])} sells what he learns to another as well.")
    return lines


def _known_state(a):
    """What the lord KNOWS of an agent: a catch, a death or a defection he has not yet been told of
    does not show."""
    if a.get("state") in ("caught", "dead", "defected") and not a.get("owner_knows", True):
        return "awaiting_orders" if a.get("task") else "running"
    if a.get("exposed") and not a.get("owner_knows", True):
        return a.get("state")
    return a.get("state")


def _agent_view(conn, a, g, day, state):
    stt = _known_state(a)
    od = None
    if stt in ("running", "awaiting_orders") and a.get("task"):
        o = task_odds(conn, state, a, day, g)
        od = {"p": o["p"], "word": o["word"]}
    task = a.get("task") or ""
    tgt = _copy_target_of(a) if task == "copy_book" else (a.get("task_target") or "")
    tcid = a.get("task_target_cid") or ""
    return {"id": a["id"], "cid": a["cid"], "name": _name(conn, a["cid"]), "state": stt,
            "task": task, "task_target": tgt, "task_target_cid": tcid, "task_target_name": _name(conn, tcid) if tcid else "",
            "task_sub": a.get("task_sub") or "", "task_label": _task_label(task, a),
            "target_tid": a.get("target_tid") or "", "target_name": g["name"].get(a.get("target_tid") or "", ""),
            "arrive_day": a.get("arrive_day"), "due_day": a.get("due_day"),
            "days_left": max(0, int(a.get("due_day") or 0) - int(day)),
            "last_result": a.get("last_result") if a.get("awaiting_ready") else "",
            "awaiting_ready": bool(a.get("awaiting_ready")), "order_pending": bool(a.get("order_inst")),
            "odds": od, "stipend_d": a.get("stipend_d")}


def book_view(conn, pid, day=None, state=None, g=None):
    """The council book's spies page: {span, active_count, overload, at_home, agent_stipend, agents,
    informers, candidates, courts, tasks}."""
    state = _ensure(state if state is not None else _fe()._load_state(conn))
    day = int(day if day is not None else _today(conn))
    g = _graph(conn, g)
    sm, sm_int, home = seat_spymaster(conn, pid, state, day)
    span = handler_span(sm_int, home)
    n, over = staff_overload(state, pid, span)
    ags = [a for a in sorted(_agents(state).values(), key=lambda x: x["id"])
           if a.get("owner_pid") == pid and a.get("state") != "dead"]
    infs = [i for i in sorted(_informers(state).values(), key=lambda x: x["id"])
            if i.get("owner_pid") == pid and i.get("state") in ("sounding", "active", "paused", "caught", "defected")]
    iv = []
    for i in infs:
        stt = i["state"]
        if stt in ("caught", "defected") and not i.get("owner_knows", True):
            stt = "active"
        _icid, _iname = _informer_shown(conn, i, pid, g)
        iv.append({"id": i["id"], "cid": _icid, "name": _iname, "state": stt,
                   "target_tid": i["target_tid"], "target_name": g["name"].get(i["target_tid"], ""),
                   "station": i["station"], "stipend_d": i["stipend_d"]})
    courts = []
    top = _top_of(g, pid)
    mine = set(_om()._subtree(g, top)) if top else set()
    for t in sorted(g["tier"]):
        if g["holder"].get(t) and g["holder"].get(t) != pid and t not in mine \
                and g["tier"][t] in ("Duke", "King", "Emperor", "Count") and _om()._realm_top(g, t) == t:
            courts.append({"id": t, "name": g["name"].get(t, t)})
    return {"span": span, "active_count": n, "overload": over, "at_home": bool(home), "spymaster": sm,
            "agent_stipend": AGENT_STIPEND, "agents": [_agent_view(conn, a, g, day, state) for a in ags],
            "informers": iv, "candidates": agent_candidates(conn, pid, state), "courts": courts,
            "tasks": [{"id": k, "label": v["label"]} for k, v in TASKS.items()]}


def _informer_shown(conn, i, pid, g=None):
    """(cid, name) of an informer as the LORD may see them: nothing but a placeholder until his
    informer is known to him (the sounding's report has reached him), then the name as he knows it -
    never a raw name or cid he has not been told."""
    known = i.get("state") != "sounding"
    rid = i.get("report_id")
    if known and rid:
        try:
            from db import carriers
            it = carriers.get(conn, rid)
            known = it is None or it.get("state") in ("committed", "void")
        except Exception:
            known = False
    if not known:
        tname = (g["name"].get(i.get("target_tid"), "") if g else "") or _title_name(conn, i.get("target_tid", ""))
        return "", f"an informer in the household of {tname}" if tname else "an informer, not yet known to you"
    try:
        from db import diplomacy
        return i["cid"], diplomacy.label_of(conn, pid, i["cid"])
    except Exception:
        return i["cid"], "a name unknown to you"


def at_court_view(conn, pid, tid, day=None):
    """{"agents", "informers", "known_plots"} for the rulers sheet's 'your people there'."""
    state = _ensure(_fe()._load_state(conn))
    g = _om()._graph(conn)
    top = _om()._realm_top(g, tid) if tid else ""
    out = {"agents": [], "informers": [], "known_plots": []}
    day = int(day if day is not None else _today(conn))
    for a in sorted(_agents(state).values(), key=lambda x: x["id"]):
        if a.get("owner_pid") == pid and a.get("target_tid") in (tid, top) and a.get("state") in SPY_STATES_ABROAD:
            out["agents"].append(_agent_view(conn, a, g, day, state))
    for i in sorted(_informers(state).values(), key=lambda x: x["id"]):
        if i.get("owner_pid") == pid and i.get("target_tid") in (tid, top) and i.get("state") in ("active", "paused"):
            _icid, _iname = _informer_shown(conn, i, pid, g)
            out["informers"].append({"id": i["id"], "cid": _icid, "name": _iname,
                                     "station": i["station"]})
    ruler = g["holder"].get(top) or ""
    fort = _om()._seat_fort(conn, ruler) if ruler else ""
    if fort:
        try:
            from db import plots
            for p in plots.plots_known_by(conn, pid):
                if str(p.get("court_id") or "") == fort:
                    out["known_plots"].append({"id": p["id"], "kind": p.get("kind"), "aim": p.get("aim"),
                                               "state": p.get("state")})
        except Exception as exc:
            print(f"[spies] known plots skipped: {exc}")
    return out
