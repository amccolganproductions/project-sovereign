"""
finance_audit.py — the steward's skim and the audit (Finances II, D3).

Doctrine, in one paragraph: the book is the steward's account. A dishonest
steward (rolled ONCE per steward from a keyed die and his traits, and stored
in the steward snapshot so the sweep never reads live traits) takes 10-20% of
the month's coin render into his own purse, and the ledger shows only what he
REPORTS (true render minus the skim). The skim is a deed — the existing
`embezzlement`, "false stewardship" — recorded through the ONE door
(deeds.record) with a deterministic id so a replay cannot double it; the
counting-room souls may have seen it, and deeds' own witness machinery
(deed_witness.resolve -> deeds.witness_choice) decides what they do. The lord
learns of it only by a witness's word or by an AUDIT: seven days, then a keyed
roll of the auditor's stewardship against the steward's, dampened when the
auditor is fond of him (the fondness rule the witnesses already obey), and
bent by `support_mod` — the one argument the future SUPPORTS epic plugs into
(souls who gain from the skim make the audit harder). A failed audit reads
"clean": that is the point of a steward who is good at it.

Two seams, kept apart on purpose:
  * month_step is a pure sweep step. The coin move is plain statements inside
    the month's one batch (allowed — purse.py's own rule is that ITS doors
    never run in a batch, and these are not its doors): the title's treasury
    is charged through gold_delta, the steward's purse is credited by a
    statement. The Deed is NOT written there. It is recorded AFTER the month
    commits, by record_skim_deed, from the "skim" flag.
  * start_audit is a player action; resolve_audits is the daily consumer.
    Both are daily-cadence work, so the single OPINION_OF edge read the roll
    needs is allowed (it is not a sweep).

The steward snapshot: finance_engine._steward_snapshot caches forever
(`if snap: return snap`). INTEGRATION: it must re-take the snapshot when the
seated steward changes. This module guards its own half — honesty is stored
with the cid it was rolled for (`honest_cid`) and a mismatch re-rolls it, and
a skim is never taken against a snapshot whose honesty belongs to another man.
"""
import json
import zlib

from db import finance_model as fm

# Keyed die for the deed's witnesses — the same discipline as finance_engine.h01
# (one per module), because record_skim_deed has no ctx.
def _h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

HONEST_BASE = 0.70                  # the share of stewards who keep honest books
# Lean, by exact trait token (lowercased, the stewardship_of trait source).
# "grasping" is not a trait the generator mints today; it is listed because the
# brief names it and a later trait pass may.
_DISHONEST_LEAN = (("greedy", 0.20), ("grasping", 0.20), ("deceitful", 0.25),
                   ("ambitious", 0.10))
_HONEST_LEAN = (("honest", 0.20), ("just", 0.10), ("diligent", 0.08),
                ("pious", 0.08))
HONEST_P_MIN, HONEST_P_MAX = 0.05, 0.97

SKIM_MIN, SKIM_SPAN = 0.10, 0.10    # 10-20% of the coin render (review: 3-8%
                                    # vanished under the +-25% harvest swing)

# The souls of the counting room who may have an eye on the account books.
# ROLE_CATALOG has no "clerk"; the raw token is matched too so a clerk minted
# later is seen, and the seneschal's workroom IS the counting room.
WITNESS_ROLES = frozenset(("clerk", "chamberlain", "pantler", "butler",
                           "seneschal"))
P_EYE = 0.25                        # each such soul, by keyed die

AUDIT_DAYS = 7                      # an audit costs a week
AUDIT_WINDOW_DAYS = 180             # "the last two quarters"
AUDIT_AUDITOR_EDGE = 8              # the auditor's stewardship + 8 ...
AUDIT_STEWARD_EDGE = 10             # ... against the steward's + 10
AUDIT_FOND_SCORE = 40               # OPINION_OF at/over which the auditor goes easy
AUDIT_FOND_MOD = 15
AUDIT_SUSPECT_EDGE = 6              # the spymaster has NAMED the steward a thief: the auditor
                                    # knows where to look (scarcity v2.11; council_intel.culprit_of)
AUDIT_SLOPE = 0.04                  # win chance per point of margin
AUDIT_P_MIN, AUDIT_P_MAX = 0.05, 0.95
TIDINGS_KEEP = 6                    # finance_state.tidings, newest last


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _fe():
    # Lazy: finance_engine is the orchestrator and will import this module.
    from db import finance_engine
    return finance_engine


def _one(conn, query, params=None):
    return _fe()._one(conn, query, params)


def _rows(conn, query, params=None):
    return _fe()._rows(conn, query, params)


def _month_key(ctx):
    return f"{int(ctx['year']):04d}-{int(ctx['month']):02d}"


def _traits_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN "
                     "c.visible_traits, c.hidden_traits", {"id": cid})
    if not row:
        return set()
    return {str(t).strip().lower() for t in (row[0] or []) + (row[1] or [])}


# ---------------------------------------------------------------------------
# 1. Honesty
# ---------------------------------------------------------------------------

OPINION_HONEST = 0.15               # a steward's opinion of his lord (-100..100)
                                    # bends his honesty by up to this much


def honest_p(traits, opinion=0):
    """The chance a steward with these (lowercased) trait tokens keeps honest
    books: 70% base, bent by temperament - and by what he thinks of his lord
    (deed reactions P2: opinion / 100 x 0.15, so a steward who loves his lord
    is likelier honest and one who hates him likelier to rob him)."""
    p = HONEST_BASE + (max(-100, min(100, int(opinion or 0))) / 100.0
                       * OPINION_HONEST)
    for token, mod in _DISHONEST_LEAN:
        if token in traits:
            p -= mod
    for token, mod in _HONEST_LEAN:
        if token in traits:
            p += mod
    return max(HONEST_P_MIN, min(HONEST_P_MAX, p))


def honest_of(conn, cid, h01, lord_cid=""):
    """Is this steward honest? One keyed die per steward (never re-rolled),
    leaned by the traits stewardship_of reads and by his opinion of the lord
    he keeps the books for. No steward -> nothing to skim."""
    if not cid:
        return True
    op = _opinion(conn, cid, lord_cid) if lord_cid else 0
    return h01(f"honest|{cid}") < honest_p(_traits_of(conn, cid), op)


def snapshot_honesty(conn, state, title_id, steward_cid, h01, lord_cid=""):
    """Store `state["steward"][title_id]["honest"]` — rolled for THIS steward.
    Re-rolled when missing or when the stored roll belongs to another man (the
    snapshot's cid differs from the seated steward's). Returns the bool."""
    snap = state.setdefault("steward", {}).get(title_id)
    if snap is None:
        # finance_engine._steward_snapshot's `if snap: return snap` would hand
        # a half-made entry to the sweep, so a snapshot made here is whole.
        snap = {"cid": steward_cid or "",
                "stw": int(_fe().stewardship_of(conn, steward_cid))
                if steward_cid else 8}
        state["steward"][title_id] = snap
    # With the lord named (the month's pass) a thin steward's honesty is read
    # AGAIN each month: the die stays his, but his opinion of the lord - which
    # bends the odds (honest_p) - is read as it stands NOW, not frozen at the
    # first month (deed reactions P2 review). Without a lord (the audit's
    # callers) the stored roll stands.
    if "honest" not in snap or snap.get("honest_cid") != steward_cid \
            or lord_cid:
        snap["honest"] = bool(honest_of(conn, steward_cid, h01, lord_cid))
        snap["honest_cid"] = steward_cid or ""
    return bool(snap["honest"])


# ---------------------------------------------------------------------------
# 2. The skim (month)
# ---------------------------------------------------------------------------

def skim_for(state, title_id, coin_render_total, month_key, h01):
    """Pence the steward takes this month: 0 if honest or no steward, else
    10-20% of the coin render by keyed die."""
    snap = (state.get("steward") or {}).get(title_id) or {}
    cid = snap.get("cid") or ""
    if not cid or snap.get("honest", True) or snap.get("honest_cid") != cid:
        return 0                      # honest, unrolled, or rolled for another man
    total = int(coin_render_total or 0)
    if total <= 0:
        return 0
    frac = SKIM_MIN + SKIM_SPAN * h01(f"skim|{title_id}|{month_key}")
    return max(0, int(total * frac))


QUIET_WEEK_DAYS = 7                 # Day 1 .. Day 7 at the lord's own seat: no natural crime


def in_quiet_week(d_ord):
    """True on the first week of the game (START_DATE .. START_DATE+6). The game deals ONE
    opening crime at the lord's seat (opening_hook); a natural skim, burglary or reeve's
    shortfall there in the same week is a second, and the user was "bombarded with
    accusations" (11-24). The world away from his seat keeps its crime."""
    try:
        from db.world_start import START_DATE
        return 0 <= int(d_ord) - START_DATE.toordinal() < QUIET_WEEK_DAYS
    except Exception:
        return False


def quiet_seat(conn, d_ord):
    """(count_title_id, county_id) of the PLAYER's own seat during the quiet week, else
    (None, None). The seat is council_session.seat_count_title and that title's capital
    county. NPC lords are never quiet."""
    if not in_quiet_week(d_ord):
        return None, None
    try:
        from db import council_session
        row = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                         "RETURN p.id ORDER BY p.id LIMIT 1")
        tid = council_session.seat_count_title(conn, row[0]) if row else None
        if not tid:
            return None, None
        cap = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(c:LocationNode) "
                         "RETURN c.id, c.type ORDER BY c.id LIMIT 1", {"t": tid})
        if not cap:
            return tid, None
        if cap[1] == "County":
            return tid, cap[0]
        # a capital set on the seat itself: the county that holds it
        co = _one(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->"
                        "(l:LocationNode {id: $l}) RETURN co.id ORDER BY co.id LIMIT 1",
                  {"l": cap[0]})
        return tid, (co[0] if co else None)
    except Exception as exc:
        print(f"[audit] quiet week seat unresolved: {exc}")
        return None, None


def month_step(conn, state, title, ctx):
    """The skim, as the month's step. Executes NOTHING: the steward's purse
    credit is a statement for the month's one batch; the treasury charge rides
    gold_delta. No ledger line — the book is the steward's account, so the
    orchestrator shows `reported_render` as the render line. The deed is
    recorded after the commit (record_skim_deed, from flags["skim"]).

    "step" is "render": the skim comes off the render before any waterfall
    charge, so it can never push the treasury below its floor."""
    out = {"lines": [], "gold_delta": 0, "stmts": [], "flags": {},
           "tidings": [], "step": "render"}
    # The skim is taken from what reached THIS title (net of tribute and the gage), once per
    # county title: `audit_render` is the sweep's own-county net; a bare ctx (a probe) falls
    # back to the gross `coin_render`.
    _src = ctx.get("audit_render")
    if _src is None:
        _src = ctx.get("coin_render")
    total = sum(int(v or 0) for v in (_src or {}).values())
    out["reported_render"] = total
    stw = ctx.get("steward") or {}
    cid = stw.get("cid") or ""
    if not cid or total <= 0 or cid == title.get("holder_cid"):
        return out                    # a holder who is his own steward robs no one
    h01 = ctx["h01"]
    lord = title.get("holder_cid") or ""
    # FR8c O3: the steward is known BEFORE the quiet week's return - state["steward"] is read all
    # month (resolve_audits, start_audit's "a steward does not audit himself", the policy and loans)
    snapshot_honesty(conn, state, title["id"], cid, h01, lord_cid=lord)
    if title.get("is_player") and in_quiet_week(ctx.get("day_ord") or 0):
        if quiet_seat(conn, ctx.get("day_ord") or 0)[0] == title.get("id"):
            return out                # week 1 at his seat: the opening crime is the only one
    month_key = _month_key(ctx)
    # THE MIND LANE (deed reactions P2): an ENRICHED steward decides by his
    # model whether to skim - asked here, in month M, about month M+1 (a sweep
    # cannot wait on a model), the answer read when that month comes. A thin
    # steward, or an enriched one never asked / not yet answered, keeps the
    # honesty roll above. 'keep_faith' skims nothing; 'skim' skims even where
    # the roll was honest.
    choice = None
    # NPC stewards sit since the macro-economy M0 (finance_engine's snapshot
    # follows the seated man): they keep the honesty roll and never queue a
    # model ask - one a month per NPC realm would starve the single LLM slot
    # the player's scenes run on.
    if title.get("is_player"):
        try:
            from db import reaction_lane
            choice = reaction_lane.skim_choice(cid, title["id"], month_key, state)
            reaction_lane.ask_steward(
                conn, cid, title["id"], lord,
                reaction_lane.month_key_after(ctx["year"], ctx["month"]), total,
                state=state)
            reaction_lane.prune_state(state, month_key)
        except Exception as exc:
            print(f"[audit] mind lane skipped: {exc}")
    if choice == "keep_faith":
        skim = 0
    elif choice == "skim":
        snap = dict((state.get("steward") or {}).get(title["id"]) or {})
        snap.update({"honest": False, "honest_cid": cid, "cid": cid})
        skim = skim_for({"steward": {title["id"]: snap}}, title["id"], total,
                        month_key, h01)
    else:
        skim = skim_for(state, title["id"], total, month_key, h01)
    if skim <= 0:
        return out
    out["gold_delta"] = -skim
    out["stmts"] = [("MATCH (c:Character {id: $cid}) "
                     "SET c.gold = coalesce(c.gold, 0) + $d",
                     {"cid": cid, "d": skim})]
    out["flags"] = {"skim": {"cid": cid, "pence": skim,
                             "month_key": month_key}}
    out["reported_render"] = total - skim
    return out


def bound_skim(aud, avail):
    """A steward can only steal coin that is there. The engine calls this with what the title's
    chest holds at the moment the skim comes off (gold plus the month's delta so far): a skim
    larger than that is cut to it, and the SAME cut goes into the steward's purse statement, the
    flag the deed is recorded from, and the lord's debit - so the engine's solvency clamp never
    has to absorb pence that the steward was still credited (that minted coin). Mutates and
    returns `aud`."""
    flag = (aud.get("flags") or {}).get("skim")
    if not flag:
        return aud
    pence = int(flag["pence"])
    take = min(pence, max(0, int(avail)))
    if take >= pence:
        return aud
    aud["reported_render"] = int(aud.get("reported_render") or 0) + (pence - take)
    if take <= 0:
        aud["gold_delta"] = 0
        aud["stmts"] = []
        aud["flags"] = {}
        return aud
    aud["gold_delta"] = -take
    aud["stmts"] = [(q, dict(p, d=take)) for q, p in (aud.get("stmts") or [])]
    aud["flags"] = dict(aud["flags"], skim=dict(flag, pence=take))
    return aud


# ---------------------------------------------------------------------------
# 3. The deed, after the commit
# ---------------------------------------------------------------------------

def _counting_room(conn, fort_id):
    """The fort's counting room if it can be found cheaply, else the fort."""
    if not fort_id:
        return ""
    try:
        for rid, blob in _rows(
                conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..4]->"
                      "(r:LocationNode) WHERE r.blob CONTAINS 'counting' "
                      "RETURN r.id, r.blob ORDER BY r.id", {"f": fort_id}):
            try:
                if (json.loads(blob or "{}") or {}).get("room_role") \
                        == "counting":
                    return rid
            except ValueError:
                continue
    except Exception:
        pass
    return fort_id


def _is_counting_soul(roles):
    from db import household_generator as hg
    toks = {str(r).strip().lower() for r in (roles or [])}
    return bool(toks & WITNESS_ROLES) or hg.role_key_of(roles) in WITNESS_ROLES


def witnesses_for(conn, deed_id, fort_id, exclude=()):
    """Counting-room souls of the fort who had an eye on the book, by keyed die
    (25% each, id order). Position is read, which is fine here: this runs
    after the month commits, in the daily pass, not in a sweep."""
    if not fort_id:
        return []
    from db import deed_witness
    seen = {}
    for q in ("MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $f}) "
              "RETURN DISTINCT c.id, c.roles",
              "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..4]->"
              "(n:LocationNode)<-[:LOCATED_IN]-(c:Character) "
              "RETURN DISTINCT c.id, c.roles"):
        try:
            for r in _rows(conn, q, {"f": fort_id}):
                seen[r[0]] = r[1]
        except Exception:
            continue
    out = []
    for cid in sorted(seen):
        if cid in exclude or not _is_counting_soul(seen[cid]):
            continue
        if not deed_witness.is_alive(conn, cid):
            continue
        if _h01(f"skimwit|{deed_id}|{cid}") < P_EYE:
            out.append(cid)
    return out


def chest_means(conn, title_id, ruler_cid=""):
    """cases C3: the `means` of a skim from this title's chest - who CARRIED a key. No chest placed
    yet: the seated holders of its offices (the set treasury_chest.reconcile would hand keys to)."""
    from db import treasury_chest as tc
    means = {"kind": "chest", "id": tc.chest_id(title_id), "title_id": title_id}
    holders, public = [], []
    try:
        holders = tc.chest_key_holders(conn, title_id)
        ruler = ruler_cid or (tc._holder(conn, title_id) or "")
        if ruler:
            from db import officer_missions as om
            seated = [h for h in (om.seat_holder(conn, ruler, o) for o in tc.DEFAULT_OFFICES) if h]
            if not holders:
                holders = seated
            # PUBLIC custody (cases C4): the seated holders of the chest's offices who CARRY a
            # key - what a council knows. `holders` stays the ground truth (secret copies too)
            # for searches; a secret copy is never read out of it to a councillor.
            public = [h for h in seated if h in set(holders)]
    except Exception as exc:
        print(f"[audit] chest holders skipped ({title_id}): {exc}")
    if holders:
        means["holders"] = sorted(set(holders))
    if public:
        means["office_holders"] = sorted(set(public))
    return means


def chest_room(conn, title_id):
    """cases C3: the room the title's treasury chest stands in ('' when no chest is placed: the
    trail then names no room - never the fort id as a room)."""
    try:
        from db import treasury_chest as tc
        return str((tc._chest(conn, title_id) or {}).get("room_id") or "")
    except Exception:
        return ""


def _lay_month_trail(conn, state, title_id, flag, day_ord, lord_cid, steward, did,
                     fort_id, county_id, minute):
    """cases C3: the trail of a PLAYER title's monthly skim (an NPC's month has no ledger and
    lays nothing). The month's account entered the render short; the reeves who handed the renders
    over (this county, this month) and the seated chancellor know the real sum."""
    from db import case_trail, deed_witness, purse
    real = int(flag.get("real_coin") or 0) if flag.get("real_coin") is not None else None
    pence = int(flag["pence"])
    led = f"led|{title_id}|{int(day_ord)}|month"
    rides = (state or {}).get("render_rides") or {}
    known = []
    if lord_cid:
        # the seated chancellor FIRST (case_trail keeps the first KNOWN_CAP; never the steward)
        from db import officer_missions as om
        known.append(om.seat_holder(conn, lord_cid, "chancellor") or "")
    if rides.get("county") == county_id and rides.get("mkey") == flag.get("month_key"):
        known += [str((t or {}).get("head") or "") for t in (rides.get("towns") or {}).values()]
    known = [c for c in dict.fromkeys(known)
             if c and c != steward and deed_witness.is_alive(conn, c)][:case_trail.KNOWN_CAP]
    record = {"mode": "short_render", "short": pence, "known_by": known}
    if real is not None:        # no real figure on the flag: no figures (never a negative `entered`)
        record["real"] = real
        record["entered"] = max(0, real - pence)
    if purse.ledger_exists(conn, led):
        record["ledger_ids"] = [led]
    case_trail.lay(conn, did, "steward_skim", place=fort_id, room=chest_room(conn, title_id),
                   minute=minute, means=chest_means(conn, title_id, lord_cid), record=record)


def record_skim_deed(conn, state, title_id, flag, day_ord, lord_cid, fort_id,
                     county_id, is_player=False):
    """Record the month's skim as an `embezzlement` deed — AFTER the month's
    commit. Idempotent: the id is deterministic, so a replay finds the deed and
    adds nothing. The witnesses are learned with queue=False and resolved
    here, the off-screen engine's own pattern (off_screen_engine._act_on):
    deeds.record(witnesses=...) would learn them with the player-bubble queue,
    which resolves nobody overnight. A witness who has already learned it (a
    replay) is not asked again. Returns the deed id (None if the record door
    declined)."""
    from db import deeds, deed_witness
    steward = flag["cid"]
    month_key = flag["month_key"]
    minute = int(day_ord) * 1440 + 600
    # The title rides in the id: one steward may keep two treasuries in a
    # month, and each skim is its own deed.
    deed_id = f"deed_embezzlement_{steward}_{title_id}_{month_key}"
    did = deeds.record(
        conn, "embezzlement", steward, victim_id=lord_cid,
        ref_id=f"treasury_{title_id}", facts=[f"pence:{int(flag['pence'])}"],
        origin="overnight", place_id=_counting_room(conn, fort_id),
        fort_id=fort_id or "", county_id=county_id or "", minute=minute,
        deed_id=deed_id)
    if not did:
        return None
    try:
        from db import cooked_books
        skim_d = int(flag["pence"])
        real_d = (int(flag["real_coin"]) if flag.get("real_coin") is not None
                  else int(flag["real_d"]) if flag.get("real_d") is not None
                  else skim_d)
        cooked_books.record_hidden_tally(
            conn, title_id, steward, month_key, real_d,
            max(0, real_d - skim_d), skim_d, day_ord, fort_id=fort_id or "")
    except Exception as exc:
        print(f"[audit] hidden tally skipped ({title_id}): {exc}")
    if is_player:
        try:
            _lay_month_trail(conn, state, title_id, flag, day_ord, lord_cid, steward, did,
                             fort_id, county_id, minute)
        except Exception as exc:
            print(f"[audit] skim trail skipped ({title_id}): {exc}")
    for w in witnesses_for(conn, did, fort_id, exclude={steward, lord_cid}):
        if not deeds.learn(conn, w, did, "saw", minute, queue=False):
            continue
        try:
            deed_witness.resolve(conn, w, did, minute)
        except Exception as exc:
            print(f"[audit] witness {w} of {did} skipped: {exc}")
    return did


# ---------------------------------------------------------------------------
# 4. The audit
# ---------------------------------------------------------------------------

def _today_ord(conn):
    import datetime
    d = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = d[0] if d and d[0] else datetime.date(1066, 1, 1)
    if hasattr(today, "date"):
        today = today.date()
    return today.toordinal()


def start_audit(conn, pid, title_id, auditor_cid, day_ord=None):
    """The lord orders the accounts gone over: seven days. One audit a title
    at a time. -> {ok, due_day} or {ok: False, reason}."""
    if not _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->"
                      "(t:TitleNode {id: $t}) RETURN t.id",
                {"p": pid, "t": title_id}):
        return {"ok": False, "reason": "that seal is not yours"}
    if not auditor_cid or not _one(conn, "MATCH (c:Character {id: $a}) "
                                         "RETURN c.id", {"a": auditor_cid}):
        return {"ok": False, "reason": "no one to go over the rolls"}
    fe = _fe()
    state = fe._load_state(conn)
    audits = state.setdefault("audit", {})
    if title_id in audits:
        return {"ok": False, "reason": "the rolls are already being gone over",
                "due_day": audits[title_id]["due_day"]}
    steward = ((state.get("steward") or {}).get(title_id) or {}).get("cid")
    if steward and steward == auditor_cid:
        return {"ok": False, "reason": "a steward does not audit himself"}
    day = int(day_ord) if day_ord is not None else _today_ord(conn)
    audits[title_id] = {"by": auditor_cid, "due_day": day + AUDIT_DAYS,
                        "support_mod": 0, "lord": pid}
    fe._save_state(conn, state)
    return {"ok": True, "due_day": day + AUDIT_DAYS}


def audit_odds(auditor_stw, steward_stw, fond, support_mod=0, suspect=False):
    """The audit's arithmetic, in one place so the probe can pin it.
    -> (margin, win chance). margin = (auditor + 8) - (steward + 10)
    - 15 if the auditor is fond of the steward - support_mod
    + AUDIT_SUSPECT_EDGE if the spymaster has named the steward (scarcity v2.11)."""
    margin = (int(auditor_stw) + AUDIT_AUDITOR_EDGE) \
        - (int(steward_stw) + AUDIT_STEWARD_EDGE) \
        - (AUDIT_FOND_MOD if fond else 0) - int(support_mod or 0) \
        + (AUDIT_SUSPECT_EDGE if suspect else 0)
    p = max(AUDIT_P_MIN, min(AUDIT_P_MAX, 0.5 + AUDIT_SLOPE * margin))
    return margin, p


def skim_deeds_of(conn, steward_cid, title_id, cutoff_minute):
    """The steward's embezzlement deeds of this treasury since `cutoff` —
    [(deed_id, pence)], oldest first. A DEDICATED query: deeds.deeds_of is
    LIMIT 12 and unfiltered, and would silently drop the old skims."""
    out = []
    for did, facts in _rows(
            conn, "MATCH (s:Character {id: $s})-[:INVOLVED_IN {role: 'actor'}]"
                  "->(d:Deed {kind: 'embezzlement'}) "
                  "WHERE d.minute >= $cutoff AND d.ref_id = $ref "
                  "RETURN d.id, d.facts ORDER BY d.minute, d.id",
            {"s": steward_cid, "cutoff": int(cutoff_minute),
             "ref": f"treasury_{title_id}"}):
        out.append((did, _pence_of(facts)))
    return out


def _pence_of(facts):
    for f in str(facts or "").split(","):
        if f.startswith("pence:"):
            try:
                return int(f[6:])
            except ValueError:
                return 0
    return 0


def _opinion(conn, frm, to):
    row = _one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                     "(b:Character {id: $b}) RETURN o.score",
               {"a": frm, "b": to})
    return int(row[0] or 0) if row else 0


def _is_player_cid(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    return bool(row) and "Player" in [str(r) for r in (row[0] or [])]


def ask_ahead(conn, state, day_ord):
    """THE LOOK-AHEAD (deed reactions P2 review): once a week in the last ten
    days of a month, every ENRICHED steward on record is asked what he will do
    with the NEXT account - so a
    month's decision exists BEFORE its sweep (the sweep itself only asks about
    the month after, and can never wait on a model). The first account a
    steward is ever seen at has no snapshot to ask from; it keeps the honesty
    roll. Cheap by construction: one pass a week, a snapshot read and one
    holder read per steward, deduped and capped by the lane."""
    import datetime
    d = datetime.date.fromordinal(int(day_ord))
    if d.day < 21:
        return                        # the last ten days of a month only
    wk = int(day_ord) // 7
    if state.get("skim_ask_wk") == wk:
        return
    state["skim_ask_wk"] = wk
    try:
        from db import reaction_lane
        key = reaction_lane.month_key_after(d.year, d.month)
        for tid, snap in sorted((state.get("steward") or {}).items()):
            cid = (snap or {}).get("cid") or ""
            if not cid:
                continue
            row = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->"
                             "(t:TitleNode {id: $t}) RETURN h.id "
                             "ORDER BY h.id LIMIT 1", {"t": tid})
            lord = (row[0] if row else "") or ""
            # the player's stewards only: NPC stewards keep the honesty roll
            # (see month_step - no model asks for NPC realms)
            if lord and lord != cid and _is_player_cid(conn, lord):
                reaction_lane.ask_steward(conn, cid, tid, lord, key, 0,
                                          state=state)
    except Exception as exc:
        print(f"[audit] skim look-ahead skipped: {exc}")


def resolve_audits(conn, state, day_ord, h01):
    """Daily: settle every audit that has fallen due. The roll is keyed on the
    title and its due day, so a catch-up replays it identically. Success learns
    every skim of the last 180 days to the lord via 'evidence'; failure (or an
    honest steward) reads clean. Either way the audit clears and a fixed-text
    tiding is left. -> [result dict]."""
    from db import deeds
    fe = _fe()
    results = []
    audits = state.setdefault("audit", {})
    for tid in sorted(audits):
        a = audits[tid]
        if int(day_ord) < int(a.get("due_day") or 0):
            continue
        steward = ((state.get("steward") or {}).get(tid) or {}).get("cid") or ""
        res = {"title_id": tid, "by": a.get("by"), "steward": steward,
               "day": int(day_ord), "found": [], "total_pence": 0,
               "clean": True, "success": False, "margin": 0, "p": 0.0,
               "fond_mod": 0, "support_mod": int(a.get("support_mod") or 0)}
        if steward and a.get("by"):
            fond = _opinion(conn, a["by"], steward) >= AUDIT_FOND_SCORE
            res["fond_mod"] = AUDIT_FOND_MOD if fond else 0
            # SUPPORTS (1.8): the supporters the auditor owes bend the
            # margin; an auditor who is himself fed by the skim finds nothing.
            from db import supports
            sup, crooked = supports.audit_support(
                conn, a["by"], steward,
                [d for d, _p in skim_deeds_of(
                    conn, steward, tid,
                    (int(day_ord) - AUDIT_WINDOW_DAYS) * 1440)])
            res["support_mod"] += sup
            res["crooked"] = crooked
            # the spymaster's named culprit (scarcity v2.11): the audit knows where to look
            from db import council_intel
            res["suspect"] = council_intel.culprit_of(state, tid) == steward
            res["margin"], res["p"] = audit_odds(
                fe.stewardship_of(conn, a["by"]),
                fe.stewardship_of(conn, steward), fond, res["support_mod"],
                suspect=res["suspect"])
            res["success"] = (not crooked and
                              h01(f"audit|{tid}|{a['due_day']}") < res["p"])
        if res["success"]:
            minute = int(day_ord) * 1440 + 600
            cutoff = (int(day_ord) - AUDIT_WINDOW_DAYS) * 1440
            lord_is_player = _is_player_cid(conn, a["lord"])
            for did, pence in skim_deeds_of(conn, steward, tid, cutoff):
                if lord_is_player:
                    from db import post_engine as pe, word
                    seat = word.seat_of(conn, a["lord"]) or ""
                    # the AUDITOR brings it - the steward is the one found out
                    stw = (a.get("by") if a.get("by") not in (None, "", steward)
                           else (word.steward_of(conn, seat) if seat else None)) or ""
                    fact = (" ".join(pe.made_known_lines(conn, {"deed_ids": [did]}, a["lord"]))
                            or (deeds.get(conn, did) or {}).get("text") or "embezzlement")
                    # CASES C5a (R2): the finding starts the case flow for the PLAYER's lord - one
                    # inquiry per found deed (crime-flow B4: open_inquiry dedupes on the deed), the
                    # auditor its investigator; an NPC lord's audit opens none. crime-flow FR8b (O7):
                    # opened in the AUDITOR's name and carried on his word (case_ids), so the case
                    # reaches the lord (lord_told) when the word does - not at dawn while he is away.
                    _cids = []
                    try:
                        from db import justice_engine as je
                        _inq = je.open_inquiry(conn, did, investigator_cid=a.get("by") or "",
                                               opened_by=stw or a.get("by") or "")
                        if (_inq or {}).get("ok") and _inq.get("case_id"):
                            _cids = [_inq["case_id"]]
                    except Exception as exc:
                        print(f"[audit] inquiry on {did} skipped: {exc}")
                    word.send_word(
                        conn,
                        facts=[fact],
                        subjects=[s for s in (steward, a.get("by"))
                                  if s and s != a["lord"]],
                        origin_id=seat,
                        scope=word.HOUSEHOLD,
                        kind="audit",
                        bearer=stw or None,
                        at_minute=minute,
                        deed_id=did,
                        case_ids=_cids or None,
                    )
                else:
                    stw = (a.get("by") if a.get("by") not in (None, "", steward)
                           else "") or ""
                    deeds.learn(conn, a["lord"], did, "evidence", minute)
                # AN AUDIT'S FINDING IS PROOF (user 10-30): the auditor read
                # the rolls himself - he holds the deed as 'evidence', so a
                # pressed case has a witness to its proof (eyewitness_count,
                # the moot's summons). The lord who was TOLD stays told.
                if stw and stw not in (steward, a["lord"]):
                    _had = deeds.via_of(conn, stw, did)
                    if _had and _had not in ("saw", "did", "evidence"):
                        deeds.set_via(conn, stw, did, "evidence")
                    elif not _had:
                        deeds.learn(conn, stw, did, "evidence", minute,
                                    feel=False, queue=False)
                res["found"].append(did)
                res["total_pence"] += pence
            res["clean"] = not res["found"]
            try:
                from db import cooked_books
                if steward:
                    _tid_item = cooked_books.tally_id(tid, steward)
                    _finder = (a.get("by") or a["lord"]) if lord_is_player else a["lord"]
                    _tally = cooked_books.uncover_tally(
                        conn, _tid_item, _finder, day_ord,
                        cutoff_days=AUDIT_WINDOW_DAYS, open_case=lord_is_player)
                    if _tally:
                        res["tally_id"] = _tid_item
                        res["tally"] = _tally
                _sf = cooked_books.reconcile_audit_shortfall(conn, tid, day_ord)
                if _sf and _sf.get("shortfall_d", 0) > 0:
                    res["chest_shortfall_d"] = _sf["shortfall_d"]
            except Exception as exc:
                print(f"[audit] tally/shortfall resolve skipped ({tid}): {exc}")
        if res["clean"]:
            if res.get("chest_shortfall_d"):
                res["tiding"] = ("The audit is done: the renders match, but the chest is "
                                 f"{fm.fmt_lsd(res['chest_shortfall_d'])} short of the books.")
            else:
                res["tiding"] = ("The audit is done, and the rolls are found in "
                                 "order.")
        else:
            res["tiding"] = ("The audit is done, and the rolls do not agree "
                             "with the coffers: "
                             f"{fm.fmt_lsd(res['total_pence'])} is unaccounted "
                             "for.")
        state.setdefault("audit_last", {})[tid] = {
            "day": res["day"], "by": res["by"], "clean": res["clean"],
            "found": len(res["found"]), "total_pence": res["total_pence"]}
        if res["found"]:
            # matters reads these to graft "Bring them to answer" on the skim
            # card (the inquiry's case suppresses the plain deed card)
            state["audit_last"][tid].update(
                {"deed_id": res["found"][-1], "deed_ids": list(res["found"]),
                 "steward_id": steward})
            if lord_is_player:
                # FR11d K5: the PLAYER's finding travels on the auditor's word (word.send_word at
                # 10:00, or his letter while the lord is away): the chancellor's elbow walk-up is
                # not a second carrier, and the card waits until the word has reached the lord.
                state["audit_last"][tid]["by_word"] = True
        tidings = state.setdefault("tidings", [])
        tidings.append(res["tiding"])
        del tidings[:-TIDINGS_KEEP]
        del audits[tid]
        results.append(res)
    return results


def audit_npc(conn, state, ruler_cid, count_tid, auditor_cid, day_ord):
    """An NPC ruler goes over one county's books (macro-economy M4). The same
    arithmetic as a player's audit (`audit_odds`, the auditor's fondness for the
    steward) with none of its machinery: no pending record, no week's wait, no
    letters, no tiding, no CaseNode - an NPC realm's audit is one keyed roll
    judged on the day it is made. It EXECUTES nothing: the caller dismisses the
    thief (council_engine) after the commit and records him as disgraced.

    `auditor_cid`: the ruler's chancellor, else the ruler himself. The roll is
    keyed on the county title and the day, so a catch-up replays it identically.
    `state["audit_last"][count_tid]` is stamped whether he is caught or cleared
    (graft's oversight term reads it).
    -> {"ok": False, "why": ...} when there is nothing to audit (no steward
    sits, or the lord keeps his own books), else {"ok": True, "caught": bool,
    "steward": cid, "by": cid, "margin": int, "p": float}."""
    snap = (state.get("steward") or {}).get(count_tid) or {}
    steward = snap.get("cid") or ""
    auditor = auditor_cid or ruler_cid
    out = {"ok": False, "caught": False, "steward": steward, "by": auditor,
           "margin": 0, "p": 0.0, "title_id": count_tid, "day": int(day_ord)}
    if not steward or steward == ruler_cid:
        out["why"] = "no_steward"        # nobody keeps the books but the lord
        return out
    if auditor == steward:
        out["why"] = "self_audit"        # a steward does not audit himself
        return out
    fe = _fe()
    fond = _opinion(conn, auditor, steward) >= AUDIT_FOND_SCORE
    out["margin"], out["p"] = audit_odds(
        fe.stewardship_of(conn, auditor), fe.stewardship_of(conn, steward), fond, 0)
    success = _h01(f"audit_npc|{count_tid}|{int(day_ord)}") < out["p"]
    dishonest = snap.get("honest") is False and snap.get("honest_cid") == steward
    out["caught"] = bool(success and dishonest)
    out["ok"] = True
    state.setdefault("audit_last", {})[count_tid] = {
        "day": int(day_ord), "by": auditor, "clean": not out["caught"],
        "found": 1 if out["caught"] else 0, "total_pence": 0}
    return out


# ---------------------------------------------------------------------------
# 5. The book's view
# ---------------------------------------------------------------------------

def view(conn, state, title):
    """What the Economy book shows of the audit. The steward's honesty is
    NEVER shown — it is hidden until found; `found_total_pence` is what the
    lord has actually learned of (from the deeds he knows), pence."""
    tid = title["id"]
    pending = (state.get("audit") or {}).get(tid)
    found_pence, found_n = 0, 0
    lord = title.get("holder_cid") or ""
    if lord:
        for (facts,) in _rows(
                conn, "MATCH (c:Character {id: $l})-[:KNOWS_DEED]->"
                      "(d:Deed {kind: 'embezzlement'}) WHERE d.ref_id = $ref "
                      "RETURN d.facts ORDER BY d.id",
                {"l": lord, "ref": f"treasury_{tid}"}):
            found_pence += _pence_of(facts)
            found_n += 1
    return {
        "audit_pending": bool(pending),
        "audit_due_day": int(pending["due_day"]) if pending else None,
        "audit_by": pending.get("by") if pending else None,
        "last_audit": (state.get("audit_last") or {}).get(tid),
        "found_total_pence": found_pence,
        "found_count": found_n,
    }
