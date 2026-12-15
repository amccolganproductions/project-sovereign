"""Epic C Phase C8 Part 3: the DEPOSE plot - the kind's requirements, backers, strike and consequence.

A depose plot is a PlotNode(kind='depose') in the ONE store (db/plots.py), stepped by the engines that already step
every plot: C2 in the player's keep (plot_leaks daily, the model's intents), C4 off-screen (court_plots weekly). This
module adds the KIND and nothing else: no stepping engine, no decision call, no war system, no letter path.
  - who may plot against whom (eligible_depose_aims), the plot's strength and the target's guard (recompute_strength);
  - the backers' weight (council / vassal / lord / household) - each raises success AND discovery (C2/C4 leaks);
  - the strike (strike_depose): by aim it reaches the EXISTING machinery - war_engine._declare_war (cb_independence for
    a vassals' break, cb_succession / cb_claim for a landed backer's rising), the council's turning, or a palace coup
    that seats the claimant through enact_deposition;
  - enact_deposition: the seat changes hands through titles.transfer inside ONE transaction (risings._success's
    shape), a secret lover's child who wins STAYS a bastard (birth_status untouched) while the parentage deed
    becomes known (user C8.Q1), the deposed PLAYER never left landless (succession latch / game over);
  - the readers other systems ask (withholds_tribute, refuses_muster, council_bloc_for_target,
    ripe_council_turning_at, claim_pressed_for - risings reads the last).
Invitations to backers are C5's (plot_schemes.send_letter_invite / answer_invitation, the speed of word); in the keep a
propositioned soul answers through C2's recruit scene + answer_plot act. rule_supporter_answer is the OFF-SCREEN keyed
verdict only. No canned voice text is written here: every line a soul speaks is the model's.

Kuzu laws kept: every CREATE writes every STRING column, no ASC-less LIMIT, no correlated EXISTS, batched reads, the
big temperament sheet is dealt BEFORE the transaction opens, one transaction block with one rollback.
"""
from __future__ import annotations

import json

from db import plots
from db.risings import h01

_rows, _one = plots._rows, plots._one

KIND = "depose"
AIMS = ("rising", "council", "vassal")
ACTIVE = ("brewing", "ripe")
LIVE_FOR_CLAIM = ("brewing", "ripe", "struck")

RIPE_DAYS_KEEP = 5               # a plot in the player's keep: at least ~4 days (plan 588)
RIPE_DAYS_OFFSCREEN = 21         # off-screen: three weekly ticks (plan 628)
ASK_COOLDOWN_DAYS = 30
STRIKE_MARGIN = 8                # an off-screen leader strikes when strength clears the guard by this
IMPATIENT_WEEKS = 8              # ... or, bold and long ripe, when it is within 5 of it (as court_plots)
MIN_COUP_INSIDERS = 2            # a bloodless palace coup requires >= 2 sworn insiders in the target's keep/vassals

SUPPORTER_STRENGTH = {"council": 12, "vassal": 18, "lord": 16, "household": 6}
COUNCIL_OFFICE_BONUS = 16        # a chancellor / marshal / spymaster / steward at the table
VASSAL_BANNER_DIV, VASSAL_BANNER_CAP = 25, 20
RECRUIT_STRENGTH = 10
CLAIM_GRADE_BONUS = {"strong": 14, "weak": 7, "secret_child": 5}
KEY_OFFICES = ("chancellor", "marshal", "spymaster", "steward")
GUARD_BASE, GUARD_INTRIGUE_MULT = 30, 2
GUARD_TIER = {"Count": 0, "Duke": 8, "King": 16, "Emperor": 24}
LOYAL_MARSHAL_GUARD = 10         # a marshal not in the plot holds the host for the lord
_TIER_RANK = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}

MOTIVE_THRESHOLD = 48
CLAIM_KINDS_STRONG = ("succession", "holy")

_FOR_TRAIT = {"Ambitious", "Fickle", "Deceitful", "Schemer"}
_AGAINST_TRAIT = {"Loyal", "Honest", "Just"}


# ---------------------------------------------------------------------------------------------- small reads
def _day(conn, now_min: int = 0) -> int:
    if now_min:
        return int(now_min) // 1440
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def _is_player(conn, cid: str) -> bool:
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": str(cid or "")}) if cid else None
    return bool(row and "Player" in [str(r) for r in (row[0] or [])])


def _alive(conn, cid: str) -> bool:
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": str(cid or "")}) if cid else None
    return bool(row) and not row[0]


def _age(conn, cid: str, day_ord: int) -> int | None:
    from db import risings
    from datetime import date
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob", {"c": str(cid or "")}) if cid else None
    if not row or row[0] is None or day_ord <= 0:
        return None
    return risings.age_on(row[0], date.fromordinal(int(day_ord)))


def _adult(conn, cid: str, day_ord: int) -> bool:
    from db import ages
    a = _age(conn, cid, day_ord)
    return a is not None and a >= ages.ADULT_AGE


def _traits(conn, cid: str) -> set[str]:
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits", {"c": str(cid or "")}) if cid else None
    return {str(t) for t in ((row[0] or []) + (row[1] or []))} if row else set()


def _intrigue(conn, cid: str) -> int:
    try:
        from db import skills
        return int(skills.skill_of(conn, cid, "intrigue") or 0)
    except Exception:
        return 0


def _held(conn, cid: str) -> list:
    """[(tid, tier, name)] the soul holds, lowest tier first."""
    from db import titles
    return titles._held(conn, cid) if cid else []


def _top_title(conn, cid: str) -> tuple:
    held = _held(conn, cid)
    return max(held, key=lambda r: (_TIER_RANK.get(r[1], 0), r[0])) if held else ()


def _detail(plot: dict | None) -> dict:
    d = (plot or {}).get("detail_obj")
    return d if isinstance(d, dict) else {}


def _fresh_detail(**over) -> dict:
    d = {"title_id": "", "claimant_cid": "", "secret_child_claim": False, "asked": {}, "in_flight": {},
         "ultimatum_day": 0, "outcome": ""}
    d.update(over)
    return d


def _merge(conn, plot_id: str, **kw) -> dict:
    cur = plots.get_plot(conn, plot_id) or {}
    det = dict(_detail(cur))
    det.update(kw)
    plots.save_detail(conn, plot_id, det)
    return det


def _depose_rows(conn, states=ACTIVE) -> list[dict]:
    """Every depose plot in `states`, in one query, ordered by id."""
    if not plots._has_plot_schema(conn):
        return []
    try:
        rows = _rows(conn, f"MATCH (p:PlotNode) WHERE p.kind = 'depose' AND p.state IN $s RETURN {plots._PLOT_COLS} "
                           "ORDER BY p.id ASC", {"s": list(states)})
    except Exception:
        return []
    return [plots._row_to_plot(r) for r in rows]


def _claims_on(conn, title_ids, day_ord: int = 0) -> list[tuple]:
    """[(cid, tid, kind)] living claimants on `title_ids`, unexpired when day_ord is given."""
    ids = sorted({t for t in title_ids if t})
    if not ids:
        return []
    try:
        rows = _rows(conn, "MATCH (c:Character)-[cl:CLAIM_ON]->(t:TitleNode) WHERE t.id IN $t AND "
                           "coalesce(c.is_dead, false) = false RETURN c.id, t.id, coalesce(cl.kind, ''), "
                           "coalesce(cl.expires_day, 0) ORDER BY c.id, t.id", {"t": ids})
    except Exception:
        return []
    return [(str(c), str(t), str(k)) for c, t, k, e in rows if not (day_ord and e and int(e) < day_ord)]


def _claim_grade(conn, claimant: str, title_ids, secret_child: bool, day_ord: int) -> str:
    """'strong' (a claim of blood / the church, or the line's first), 'weak' (any other claim), 'secret_child', or ''."""
    if secret_child:
        return "secret_child"
    kinds = [k for c, t, k in _claims_on(conn, title_ids, day_ord) if c == claimant]
    if any(k in CLAIM_KINDS_STRONG for k in kinds):
        return "strong"
    ids = sorted({t for t in title_ids if t})
    if ids and claimant:
        row = _one(conn, "MATCH (c:Character {id: $c})-[r:HEIR_TO]->(t:TitleNode) WHERE t.id IN $t AND "
                         "r.line_of_succession = 1 RETURN t.id ORDER BY t.id", {"c": claimant, "t": ids})
        if row:
            return "strong"
    return "weak" if kinds else ""


def _is_secret_child(conn, cid: str) -> bool:
    try:
        from db import death_engine as de
        return bool(cid) and de.is_secret_lover_child(conn, cid)
    except Exception:
        return False


def _seat_office(conn, ruler: str, cid: str) -> str:
    try:
        from db import council_engine, officer_missions
        for seat in council_engine.SEATS:
            if officer_missions.seat_holder(conn, ruler, seat) == cid:
                return seat
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------------------------------------- the pressed claim
def claim_pressed_for(conn, claimant_cid: str, title_id: str = "") -> bool:
    """True when an active ('brewing'|'ripe'|'struck') depose plot presses `claimant_cid`'s claim (on `title_id` when
    given) AND an ADULT hand is behind it - the plot's leader (the pretender himself when adult, else a kingmaker) is
    alive and of age (ruling c8.0 A: the minor / the secret lover's child is seated under Epic A regency, never
    alone). risings.eligible / contenders_of read this; with no plot it is False and the dormant filters stand."""
    cid = str(claimant_cid or "")
    if not cid:
        return False
    day = _day(conn)
    for p in _depose_rows(conn, LIVE_FOR_CLAIM):
        d = _detail(p)
        if str(d.get("claimant_cid") or "") != cid:
            continue
        if title_id and str(d.get("title_id") or "") != str(title_id):
            continue
        leader = str(p.get("leader_id") or "")
        if leader and _alive(conn, leader) and _adult(conn, leader, day):
            return True
    return False


# ---------------------------------------------------------------------------------------------- who may plot
def eligible_depose_aims(conn, actor_cid: str, target_cid: str, day_ord: int = 0) -> list[dict]:
    """[{'aim', 'title_id', 'claimant_cid', 'secret_child_claim', 'why'}] open to `actor_cid` against `target_cid`.
    (a) the actor's OWN claim / first-in-line on the target's seat; (b) kingmaking a living claimant he is kin to, a
    rival of the target's, or a councillor / vassal of the target (a secret lover's child included - his parent or
    kin who knows may press it); (c) a council turning (the actor sits on the target's board); (d) a vassal's
    withholding (the actor holds a title under the target's)."""
    actor, target = str(actor_cid or ""), str(target_cid or "")
    out: list[dict] = []
    if not actor or not target or actor == target or not _alive(conn, actor) or not _alive(conn, target):
        return out
    top = _top_title(conn, target)
    if not top:
        return out
    tid = top[0]
    day = day_ord or _day(conn)
    claimants = _claims_on(conn, [r[0] for r in _held(conn, target)], day)
    seen: set[str] = set()

    def add(aim, claimant, why):
        key = f"{aim}|{claimant}"
        if key in seen:
            return
        seen.add(key)
        out.append({"aim": aim, "title_id": tid, "claimant_cid": claimant,
                    "secret_child_claim": bool(claimant) and _is_secret_child(conn, claimant), "why": why})

    council_of = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')", {"c": actor})
    on_board = bool(council_of and council_of[0] == target)
    under = _one(conn, "MATCH (c:Character {id: $a})-[:HOLDS_TITLE]->(:TitleNode)-[:DE_FACTO_VASSAL_OF]->(:TitleNode)"
                       "<-[:HOLDS_TITLE]-(t:Character {id: $t}) RETURN t.id", {"a": actor, "t": target}) is not None
    rival = _one(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]->(t:Character {id: $t}) RETURN t.id", {"a": actor, "t": target}) is not None
    first = _one(conn, "MATCH (c:Character {id: $c})-[r:HEIR_TO]->(t:TitleNode {id: $t}) WHERE r.line_of_succession <= 2 "
                       "RETURN t.id", {"c": actor, "t": tid}) is not None
    mine = [k for c, t, k in claimants if c == actor]
    if mine or first:
        add("rising", actor, "his own claim" if mine else "next in line")
        if on_board:
            add("council", actor, "his own claim, with a seat at their board")
    from db import paternity
    kin_of: dict[str, bool] = {}
    for c, t, k in claimants:
        if c == actor or c in kin_of:
            continue
        kin = _one(conn, "MATCH (a:Character {id: $a})-[:IS_PARENT_OF]->(c:Character {id: $c}) RETURN c.id", {"a": actor, "c": c}) \
            or _one(conn, "MATCH (c:Character {id: $c})-[:IS_PARENT_OF]->(a:Character {id: $a}) RETURN c.id", {"a": actor, "c": c}) \
            or paternity.sire_of(conn, c) == actor or paternity.sire_of(conn, actor) == c
        kin_of[c] = bool(kin)
        if kin or rival or on_board or under:
            why = "kin to the claimant" if kin else "a rival of theirs" if rival else "of their board" if on_board else "under their banner"
            add("rising", c, why)
            if on_board:
                add("council", c, why)
    if under:
        add("vassal", "", "under their banner, with a grievance to carry")
    return out


# ---------------------------------------------------------------------------------------------- begin / strength
def begin_depose(conn, leader_id: str, target_id: str, *, aim: str, title_id: str, claimant_cid: str = "",
                 now_min: int = 0, in_keep: bool = False, place_id: str = "") -> str | None:
    """Create the PlotNode(kind='depose') through plots.create_plot (the leader's secret plot_begun deed with it,
    treason being a crime since C3). `in_keep` marks it c2_plot (stepped by the keep's model + plot_leaks), else
    c4_plot (stepped by the weekly court pass). Returns the plot id or None (bad aim, the title is not the target's,
    the leader already leads a plot, a dead soul)."""
    leader, target, claimant = str(leader_id or ""), str(target_id or ""), str(claimant_cid or "")
    if aim not in AIMS or not leader or not target or leader == target:
        return None
    if not _alive(conn, leader) or not _alive(conn, target) or (claimant and not _alive(conn, claimant)):
        return None
    held_ids = {r[0] for r in _held(conn, target)}
    if title_id not in held_ids or (aim != "vassal" and not claimant):
        return None
    now = int(now_min or 0) or _day(conn) * 1440
    from db import plot_schemes
    court = plot_schemes.court_of_soul(conn, target) or place_id
    days = RIPE_DAYS_KEEP if in_keep else RIPE_DAYS_OFFSCREEN
    secret = bool(claimant) and _is_secret_child(conn, claimant)
    det = _fresh_detail(title_id=title_id, claimant_cid=claimant, secret_child_claim=secret)
    det["c2_plot" if in_keep else "c4_plot"] = True
    det["origin"] = "keep" if in_keep else "court_plot"
    pid = plots.create_plot(
        conn, kind=KIND, aim=aim, leader_id=leader, target_id=target, court_id=court, started_min=now,
        ripe_min=now + days * 1440 + int(720 * h01(f"depose_ripe|{leader}|{target}|{now // 1440}")),
        detail=det, leader_job="pretender" if leader == claimant else "kingmaker", state="brewing",
        place_id=str(place_id or court), record_deed=True)
    if pid:
        recompute_strength(conn, pid, now // 1440)
    return pid


def supporter_job_for(conn, plot: dict, candidate_cid: str) -> str:
    """'council' (sits on the target's board) | 'vassal' (holds a title under the target's) | 'lord' (another landed
    ruler) | 'household' (anyone else of his keep)."""
    cand, target = str(candidate_cid or ""), str((plot or {}).get("target_id") or "")
    if not cand:
        return "household"
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')", {"c": cand})
    if row and row[0] and row[0] == target:
        return "council"
    if _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode)-[:DE_FACTO_VASSAL_OF]->(:TitleNode)"
                  "<-[:HOLDS_TITLE]-(t:Character {id: $t}) RETURN t.id", {"c": cand, "t": target}):
        return "vassal"
    return "lord" if _held(conn, cand) else "household"


def _supporter_weight(conn, plot: dict, m: dict) -> int:
    job = str(m.get("job") or "") or supporter_job_for(conn, plot, str(m["cid"]))
    w = SUPPORTER_STRENGTH.get(job, SUPPORTER_STRENGTH["household"])
    if job == "council" and _seat_office(conn, str(plot.get("target_id") or ""), str(m["cid"])) in KEY_OFFICES:
        w += COUNCIL_OFFICE_BONUS
    elif job == "vassal":
        row = _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                         "RETURN max(coalesce(t.military_strength, 0))", {"c": str(m["cid"])})
        w += min(VASSAL_BANNER_CAP, int((row[0] or 0) if row else 0) // VASSAL_BANNER_DIV)
    return w


def _member_depose_job(conn, plot: dict, m: dict) -> str:
    """The job a member plays AGAINST THIS TARGET. The keep, the parley and the C5 letter write supporters with
    job='' and recruits with 'hand' / 'voice' (never 'council' / 'vassal'), so a raw m['job'] check misses them all:
    a stored depose job stands, anything else is read from where the soul stands to the target (as _supporter_weight)."""
    job = str(m.get("job") or "")
    if job in ("council", "vassal", "lord", "household"):
        return job
    return supporter_job_for(conn, plot, str(m["cid"]))


def _pressure_bonus(conn, title_id: str) -> int:
    """The realm's own discontent (risings' pressure on the target's top title) lends a rising a hand."""
    try:
        from db import finance_engine, risings
        st = finance_engine._load_state(conn) or {}
        v = float(((st.get(risings.STATE_KEY) or {}).get(title_id) or {}).get("v") or 0.0)
        return int(max(0.0, v - 30.0) * 0.3)
    except Exception:
        return 0


def recompute_strength(conn, plot_id: str, day_ord: int | None = None) -> tuple[int, int]:
    """(strength, guard), and persist strength. strength = the leader's intrigue + the claimant's grade + every
    backer's weight (supporters by job, recruits a flat hand) + the realm's pressure; guard = the target's wits and
    rank, and a marshal of his not in the plot. Each backer adds to strength; discovery is the C2/C4 leak pass's.
    `day_ord` is the day being READ (c8_daily replays missed days while the clock already stands at the last of
    them: a replayed day reads its own claims, not the jump's end); None = the live clock."""
    plot = plots.get_plot(conn, plot_id)
    if not plot or plot.get("kind") != KIND:
        return (0, 0)
    d = _detail(plot)
    target, leader, tid = str(plot["target_id"]), str(plot["leader_id"]), str(d.get("title_id") or "")
    members = plots.members_of(conn, plot_id)
    day = int(day_ord) if day_ord else _day(conn)
    held = [r[0] for r in _held(conn, target)] or [tid]
    strength = _intrigue(conn, leader)
    strength += CLAIM_GRADE_BONUS.get(_claim_grade(conn, str(d.get("claimant_cid") or ""), held,
                                                   bool(d.get("secret_child_claim")), day), 0)
    for m in members:
        if m["role"] == "supporter":
            strength += _supporter_weight(conn, plot, m)
        elif m["role"] == "recruit":
            strength += RECRUIT_STRENGTH
    if str(plot.get("aim")) == "rising":
        strength += _pressure_bonus(conn, tid)
    top = _top_title(conn, target)
    guard = GUARD_BASE + GUARD_INTRIGUE_MULT * _intrigue(conn, target) + GUARD_TIER.get(top[1] if top else "", 0)
    try:
        from db import officer_missions
        marshal = officer_missions.seat_holder(conn, target, "marshal")
    except Exception:
        marshal = ""
    if marshal and marshal not in {m["cid"] for m in members}:
        guard += LOYAL_MARSHAL_GUARD
    strength = max(0, int(strength))
    conn.execute("MATCH (p:PlotNode {id: $id}) SET p.strength = $s", {"id": plot_id, "s": strength})
    return (strength, int(guard))


# ---------------------------------------------------------------------------------------------- the off-screen verdict
def rule_supporter_answer(conn, plot: dict, candidate_cid: str, day_ord: int) -> str:
    """OFF-SCREEN (and the model-less understudy) keyed verdict for a soul asked to back the plot:
    'pledge' | 'refuse' | 'inform'. Traits (Ambitious / Fickle / Deceitful / Schemer lean to it; Loyal / Honest / Just
    against), a standing grievance against the target (IS_RIVAL, a refused_fealty), the soul's regard of target vs
    claimant, and the stance he holds of the plot's deeds (plots.would_be_supporters' 'for'). Keyed on
    (plot, soul, day): never a die. In the keep a propositioned soul answers by C2's answer_plot act instead."""
    cand, target = str(candidate_cid or ""), str(plot.get("target_id") or "")
    d = _detail(plot)
    claimant = str(d.get("claimant_cid") or plot.get("leader_id") or "")
    tr = _traits(conn, cand)
    score = 10 * len(tr & _FOR_TRAIT) - 12 * len(tr & _AGAINST_TRAIT)
    if _one(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]->(t:Character {id: $t}) RETURN t.id", {"a": cand, "t": target}):
        score += 20
    if _one(conn, "MATCH (v:Character {id: $v})-[:INVOLVED_IN {role: 'vassal'}]->(d:Deed {kind: 'refused_fealty'})"
                  "<-[:INVOLVED_IN {role: 'lord'}]-(l:Character {id: $l}) RETURN d.id ORDER BY d.id", {"v": cand, "l": target}):
        score += 20
    op_t = _one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score", {"a": cand, "b": target})
    op_c = _one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score", {"a": cand, "b": claimant})
    ot, oc = int((op_t or [0])[0] or 0), int((op_c or [0])[0] or 0)
    score += (oc - ot) // 4
    if cand in set(plots.would_be_supporters(conn, str(plot["id"]))):
        score += 25
    roll = (h01(f"depose_ask|{plot['id']}|{cand}|{int(day_ord)}") - 0.5) * 30
    if score + roll >= 15:
        return "pledge"
    if tr & {"Loyal", "Honest"} and ot >= 20 and score + roll <= -10:
        return "inform"
    return "refuse"


# ---------------------------------------------------------------------------------------------- readers
def withholds_tribute(conn, vassal_tid: str, liege_tid: str) -> bool:
    """True when the holder of `vassal_tid` stands in a RIPE depose plot (aim 'vassal' or 'rising', or job 'vassal')
    against the holder of `liege_tid` - a vassal poised to break stops paying. (A plot still brewing in secret keeps
    paying: a withheld render would give it away.)"""
    from db import titles
    v, l = titles._holder(conn, vassal_tid), titles._holder(conn, liege_tid)
    if not v or not l:
        return False
    for p in _depose_rows(conn, ("ripe",)):
        if p["target_id"] != l:
            continue
        for m in plots.members_of(conn, p["id"]):
            if m["cid"] == v and (p["aim"] in ("vassal", "rising") or _member_depose_job(conn, p, m) == "vassal"):
                return True
    return False


def refuses_muster(conn, vassal_tid: str, liege_ruler_cid: str) -> bool:
    """True when the holder of `vassal_tid` is in a RIPE depose plot against `liege_ruler_cid`: he will not ride."""
    from db import titles
    v = titles._holder(conn, vassal_tid)
    if not v or not liege_ruler_cid:
        return False
    for p in _depose_rows(conn, ("ripe",)):
        if p["target_id"] == liege_ruler_cid and any(m["cid"] == v for m in plots.members_of(conn, p["id"])):
            return True
    return False


def council_bloc_for_target(conn, ruler_cid: str, seated_cids) -> tuple[dict | None, list[str]]:
    """(the active council-aim depose plot against `ruler_cid`, the seated cids who are in it) or (None, []).
    `seated_cids` is a LIST OF CIDS (council_session.attendees returns (seated, excused) dicts - unpack first)."""
    seated = {str(c) for c in (seated_cids or ()) if c}
    for p in _depose_rows(conn, ACTIVE):
        if p["target_id"] == str(ruler_cid or "") and p["aim"] == "council":
            inside = sorted(m["cid"] for m in plots.members_of(conn, p["id"]) if m["cid"] in seated)
            return p, inside
    return None, []


def _ultimatum_stands(conn, plot: dict, minute: int = 0) -> bool:
    """A council ultimatum stands only while a SEATED, free (not gaoled, exiled or excused), living MAJORITY of the
    board (at least 2) is in the plot - the same test strike_depose lays it on. When the bloc has lost that (the
    plotters gaoled, dismissed or dead) the ultimatum LAPSES: ultimatum_day clears (the plot may press again if the
    majority is regained), or, with no live plotter left, the plot is abandoned. The lord is told nothing: the card
    on his docket is simply gone, because the table no longer stands against him."""
    seated = {str(c) for c in _seated_cids(conn, plot)}
    members = plots.members_of(conn, plot["id"])
    inside = [m["cid"] for m in members if m["cid"] in seated and _alive(conn, m["cid"])]
    if len(inside) >= 2 and len(inside) * 2 > len(seated):
        return True
    try:
        if not any(_alive(conn, m["cid"]) for m in members):
            plots.set_state(conn, plot["id"], "abandoned", now_min=int(minute or 0) or _day(conn) * 1440)
        else:
            _merge(conn, plot["id"], ultimatum_day=0)
    except Exception as exc:
        print(f"[plot_depose] lapsed ultimatum not recorded: {exc}")
    return False


def ripe_council_turning_at(conn, fort_id: str, ruler_cid, day_ord: int) -> dict | None:
    """The ripe council-turning ultimatum laid before `ruler_cid` (the player) at `fort_id`, or None:
    {plot_id, leader_id, claimant_cid, title_id, ultimatum_day, member_cids}. For the docket card (matters).
    Stands only while the seated free majority is still in the plot (_ultimatum_stands: otherwise it lapses)."""
    for p in _depose_rows(conn, ("ripe",)):
        d = _detail(p)
        if p["aim"] == "council" and p["target_id"] == str(ruler_cid or "") and int(d.get("ultimatum_day") or 0) > 0 \
                and not d.get("outcome") and (not fort_id or not p["court_id"] or p["court_id"] == fort_id):
            if not _ultimatum_stands(conn, p, int(day_ord or 0) * 1440):
                continue
            return {"plot_id": p["id"], "leader_id": p["leader_id"], "claimant_cid": str(d.get("claimant_cid") or ""),
                    "title_id": str(d.get("title_id") or ""), "ultimatum_day": int(d["ultimatum_day"]),
                    "member_cids": [m["cid"] for m in plots.members_of(conn, p["id"])]}
    return None


# ---------------------------------------------------------------------------------------------- the strike
def _board_by_seat(conn, target: str) -> list[str]:
    """His councillors by their seat alone: living, and not held in anyone's cells."""
    row = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $t AND "
                      "coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"t": target})
    out = []
    for r in row:
        try:
            from db import dungeon
            if dungeon.held(conn, str(r[0])):
                continue
        except Exception:
            pass
        out.append(str(r[0]))
    return out


def _seated_cids(conn, plot: dict) -> list[str]:
    target = str(plot["target_id"])
    try:
        from db import council_session
        seated, _excused = council_session.attendees(conn, str(plot.get("court_id") or ""), target)
        cids = [str(m["cid"]) for m in (seated or ()) if m.get("cid")]
    except Exception:
        return _board_by_seat(conn, target)
    if not cids:
        # A keep whose interior the world has not stored (no Structures under the fort: an unwalked NPC keep, and on
        # some worlds even the lord's own until it is built) has an EMPTY household roster, so attendees finds nobody
        # and no council could ever turn there (C8 Part 7). With no roster to read, the board is who holds a seat.
        # A keep with a real roster is read as it sits (nobody seated there is a real empty table).
        try:
            from db import roster as _roster
            if _roster.fort_roster(conn, str(plot.get("court_id") or "")):
                return cids
        except Exception:
            pass
        return _board_by_seat(conn, target)
    return cids


def _refused_fealty(conn, vassal: str, lord: str, minute: int) -> None:
    if not vassal or not lord or vassal == lord:
        return
    try:
        from db import swearing
        swearing._mint_refused_fealty(conn, vassal, lord, minute)
    except Exception as exc:
        print(f"[plot_depose] refused_fealty skipped: {exc}")


def _rival(conn, a: str, b: str) -> None:
    try:
        from db import drama_engine
        drama_engine._ensure_flag_edge(conn, a, b, "IS_RIVAL")
    except Exception as exc:
        print(f"[plot_depose] rivalry skipped: {exc}")


def _war_open(conn, atk_top: str, def_top: str, day_ord: int | None = None):
    """(ctx, tops_at_war) from the war engine; or (None, None) when war is unreadable."""
    try:
        from db import war_engine
        ctx = war_engine.WarContext(conn, int(day_ord) if day_ord else _day(conn))
        return ctx, war_engine._tops_at_war(war_engine.active_wars(conn))
    except Exception as exc:
        print(f"[plot_depose] war unread: {exc}")
        return None, None


def _declare(conn, cb_id: str, atk_top: str, def_top: str, day_ord: int, *, private: bool = False) -> str:
    """Declare through the ONE writer, war_engine._declare_war, when the cause is lawful today, no truce holds,
    and neither realm is already at war. Returns the war id or ''."""
    from db import war_catalog, war_engine
    ctx, busy = _war_open(conn, atk_top, def_top, day_ord)
    if ctx is None or atk_top in busy or def_top in busy or ctx.realm_top(def_top) in busy:
        return ""
    if ctx.truce_between(atk_top, def_top) or ctx.truce_between(ctx.realm_top(atk_top), ctx.realm_top(def_top)):
        return ""
    openings = war_catalog.get(cb_id)["valid"](conn, ctx, atk_top, def_top)
    if not openings:
        return ""
    return war_engine._declare_war(conn, ctx, cb_id, atk_top, def_top, openings[0], day_ord, [], private=private,
                                   raid=war_catalog.is_raid(cb_id)) or ""


def _truce_blocks_rising(conn, plot: dict, members: list[dict], day_ord: int) -> bool:
    """True when an active TRUCE_WITH blocks a landed backer from declaring war against the target."""
    target_top = _top_title(conn, str(plot["target_id"]))
    if not target_top:
        return False
    ctx, _busy = _war_open(conn, "", target_top[0], day_ord)
    if ctx is None:
        return False
    def_realm = ctx.realm_top(target_top[0])
    for backer in _landed_backers(conn, plot, members):
        top = _top_title(conn, backer)
        if not top or top[0] == target_top[0]:
            continue
        if ctx.truce_between(top[0], target_top[0]) or ctx.truce_between(ctx.realm_top(top[0]), def_realm):
            return True
    return False


def _insider_backers(conn, plot: dict, members: list[dict], day_ord: int) -> list[str]:
    """Non-leader sworn backers inside the target's castle or vassal ranks (living, not gaoled)."""
    leader, target = str(plot.get("leader_id") or ""), str(plot.get("target_id") or "")
    from db import plot_schemes
    target_court = str(plot.get("court_id") or "") or plot_schemes.court_of_soul(conn, target)
    cands = [m for m in members if m.get("role") in ("supporter", "recruit")
             and str(m.get("cid") or "") not in ("", leader, target) and _alive(conn, str(m["cid"]))]
    shut = _gaoled(conn, [str(m["cid"]) for m in cands], day_ord) if cands else set()
    out: list[str] = []
    for m in cands:
        cid = str(m["cid"])
        if cid in shut:
            continue
        job = _member_depose_job(conn, plot, m)
        if job in ("council", "vassal"):
            out.append(cid)
        elif job == "household":
            if not target_court or plot_schemes.court_of_soul(conn, cid) == target_court:
                out.append(cid)
    return out


def _landed_backers(conn, plot: dict, members: list[dict]) -> list[str]:
    """Backers (leader first) who hold a title: the hand a war can be fought under."""
    order = [str(plot["leader_id"])] + [m["cid"] for m in members if m["cid"] != plot["leader_id"]
                                        and m["role"] in ("supporter", "recruit")
                                        and _member_depose_job(conn, plot, m) in ("vassal", "lord")]
    return [c for c in order if c and _held(conn, c) and _alive(conn, c)]


def _ensure_claim(conn, claimant: str, title_id: str, day_ord: int) -> str:
    """The claim a war presses: the claimant's own unexpired claim on a title of the target's, else a fabricated one
    (10 years, like the officers' missions mint). Returns the kind that stands."""
    if not claimant:
        return ""
    have = [k for c, t, k in _claims_on(conn, [title_id], day_ord) if c == claimant]
    if have:
        return sorted(have, key=lambda k: (k not in CLAIM_KINDS_STRONG, k))[0]
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:CLAIM_ON {kind: 'fabricated', "
                 "since_day: $d, expires_day: $e}]->(t)", {"c": claimant, "t": title_id, "d": int(day_ord),
                                                           "e": int(day_ord) + 3650})
    return "fabricated"


def _war_for_claim(conn, plot: dict, members: list[dict], day_ord: int) -> str:
    """A rising's war: a landed backer presses the claimant's claim on the target's seat (cb_succession for a claim of
    blood, cb_claim otherwise). '' when no landed backer, no lawful opening, or either side is at war."""
    d = _detail(plot)
    claimant, title_id = str(d.get("claimant_cid") or ""), str(d.get("title_id") or "")
    target_top = _top_title(conn, str(plot["target_id"]))
    if not claimant or not target_top:
        return ""
    kind = _ensure_claim(conn, claimant, title_id, day_ord)
    cb = "cb_succession" if kind == "succession" else "cb_claim"
    for backer in _landed_backers(conn, plot, members):
        top = _top_title(conn, backer)
        if not top or top[0] == target_top[0]:
            continue
        wid = _declare(conn, cb, top[0], target_top[0], day_ord)
        if wid:
            return wid
    return ""


def _fail(conn, plot: dict, day_ord: int, outcome: str, events_out=None) -> dict:
    """The blow failed or was found: state 'failed', the target learns the plot's deeds (an NPC; the player only by
    word, never a rule), and off-screen the court's exposure door (counterplay) decides who is seized."""
    pid = plot["id"]
    minute = day_ord * 1440 + 21 * 60
    _merge(conn, pid, outcome=outcome, struck_min=minute)
    plots.set_state(conn, pid, "failed", now_min=minute)
    base = {"ok": True, "outcome": outcome, "state": "failed", "plot_id": pid, "exposed": True}
    target = str(plot["target_id"])
    try:
        from db import deeds
        did = f"deed_plot_begun_{pid}"
        if target and not _is_player(conn, target) and deeds.get(conn, did) is not None:
            deeds.learn(conn, target, did, "told", minute, queue=False)
        if not _detail(plot).get("c2_plot"):
            from db import court_plot_outcomes, plot_schemes
            fresh = plots.get_plot(conn, pid) or plot
            court_plot_outcomes.resolve_exposure(conn, fresh, plots.members_of(conn, pid),
                                                 plot_schemes._court_ctx(conn, fresh, day_ord), day_ord,
                                                 after_strike=True)
    except Exception as exc:
        print(f"[plot_depose] exposure skipped: {exc}")
    return base


def _win(conn, plot: dict, day_ord: int, cause: str, outcome: str, events_out=None) -> dict:
    res = enact_deposition(conn, plot, day_ord, cause=cause, events_out=events_out)
    if not res.get("ok"):
        return {"ok": False, "reason": res.get("reason", "enact_failed"), "deferred": True, "plot_id": plot["id"]}
    return {"ok": True, "outcome": outcome, "state": "succeeded", "plot_id": plot["id"], **{
        k: v for k, v in res.items() if k not in ("ok",)}}


def _success_p(strength: int, guard: int) -> float:
    return max(0.10, min(0.90, 0.50 + (int(strength) - int(guard)) / 100.0))


def strike_depose(conn, plot_id: str, now_min: int, *, events_out: list | None = None,
                  seated_cids=None) -> dict:
    """Execute a ripe depose plot by aim. Returns {ok, outcome, state, plot_id, ...}; ok False with deferred True
    means nothing happened and the plot waits (the caller may try again). Never deposes the player headlessly.
      vassal  every vassal backer records a public refused_fealty and turns rival; war under cb_independence when
              lawful (the victory stamps independence), else a quiet break (set_independent) when strength clears
              the guard, else the blow fails and is found out. outcome 'vassal_break'.
      council needs the seated majority (> half, at least 2). Against the PLAYER: stamps ultimatum_day and stops
              (outcome 'ultimatum'; the player answers by answer_council_turning). Against an NPC: keyed roll of
              strength vs guard; carried -> enact_deposition('council_turning') 'council_yield'; resisted -> the
              councillors defect (refused_fealty), a landed backer's claim war if any ('council_defied') else failed.
      rising  a landed backer's claim war ('rising_war'); else a palace coup: keyed strength vs guard ->
              enact_deposition ('coup') else failed + exposed. A coup against the PLAYER is a scene, not a rule:
              deferred with reason 'needs_scene'.
    """
    plot = plots.get_plot(conn, plot_id)
    base = {"ok": False, "plot_id": str(plot_id or ""), "kind": KIND}
    if not plot or plot.get("kind") != KIND:
        return {**base, "reason": "no_plot"}
    if plot["state"] == "brewing" and int(now_min) >= int(plot.get("ripe_min") or 0):
        plots.step_plot(conn, plot_id, int(now_min))
        plot = plots.get_plot(conn, plot_id)
    if plot["state"] != "ripe":
        return {**base, "reason": "not_ripe", "deferred": True}
    d = _detail(plot)
    if d.get("outcome"):
        return {**base, "reason": "already_struck", "deferred": True}
    day, minute = int(now_min) // 1440, int(now_min)
    target, aim = str(plot["target_id"]), str(plot["aim"])
    if not _alive(conn, target) or not _alive(conn, str(plot["leader_id"])):
        plots.set_state(conn, plot_id, "abandoned", now_min=minute)
        return {**base, "reason": "gone", "state": "abandoned"}
    held_ids = {r[0] for r in _held(conn, target)}
    if str(d.get("title_id") or "") not in held_ids:
        plots.set_state(conn, plot_id, "abandoned", now_min=minute)
        return {**base, "reason": "seat_changed_hands", "state": "abandoned"}
    strength, guard = recompute_strength(conn, plot_id, day)
    plot = plots.get_plot(conn, plot_id)
    members = plots.members_of(conn, plot_id)
    target_is_player = _is_player(conn, target)
    roll = h01(f"depose_strike|{plot_id}|{day}")
    p = _success_p(strength, guard)

    if aim == "vassal":
        top_v = []
        for m in members:
            if m["role"] == "supporter" and _member_depose_job(conn, plot, m) != "vassal":
                continue
            if _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode)-[:DE_FACTO_VASSAL_OF]->(:TitleNode)"
                          "<-[:HOLDS_TITLE]-(t:Character {id: $t}) RETURN t.id", {"c": m["cid"], "t": target}):
                top_v.append(m["cid"])
        if not top_v:
            plots.set_state(conn, plot_id, "abandoned", now_min=minute)
            return {**base, "reason": "no_vassal_left", "state": "abandoned"}
        for v in top_v:
            _refused_fealty(conn, v, target, minute)
            _rival(conn, v, target)
        war = ""
        tt = _top_title(conn, target)
        for v in top_v:
            vt = [r for r in _held(conn, v)]
            direct = [r for r in vt if _one(conn, "MATCH (a:TitleNode {id: $a})-[:DE_FACTO_VASSAL_OF]->(b:TitleNode {id: $b}) "
                                                  "RETURN b.id", {"a": r[0], "b": tt[0] if tt else ""})]
            if direct:
                war = _declare(conn, "cb_independence", direct[0][0], tt[0], day, private=True)
                if war:
                    break
        if not war:
            if roll >= p:
                return _fail(conn, plot, day, "vassal_failed", events_out)
            from db import titles
            for v in top_v:
                for r in _held(conn, v):
                    if _one(conn, "MATCH (a:TitleNode {id: $a})-[:DE_FACTO_VASSAL_OF]->(:TitleNode) RETURN a.id", {"a": r[0]}):
                        titles.set_independent(conn, r[0], day)
        _merge(conn, plot_id, outcome="vassal_break", struck_min=minute, war_id=war)
        plots.set_state(conn, plot_id, "succeeded", now_min=minute)
        return {**base, "ok": True, "outcome": "vassal_break", "state": "succeeded", "war_id": war}

    if aim == "council":
        seated = [str(c) for c in (seated_cids if seated_cids is not None else _seated_cids(conn, plot))]
        inside = [m["cid"] for m in members if m["cid"] in set(seated)]
        if len(inside) < 2 or len(inside) * 2 <= len(seated):
            return {**base, "reason": "no_majority", "deferred": True}
        if target_is_player:
            if not int(d.get("ultimatum_day") or 0):
                _merge(conn, plot_id, ultimatum_day=day)
            return {**base, "ok": True, "outcome": "ultimatum", "state": "ripe", "ultimatum": True}
        if roll < p:
            return _win(conn, plot, day, "council_turning", "council_yield", events_out)
        return _defied(conn, plot, members, day, events_out)

    # rising
    war = _war_for_claim(conn, plot, members, day)
    if war:
        _merge(conn, plot_id, outcome="rising_war", struck_min=minute, war_id=war)
        plots.set_state(conn, plot_id, "succeeded", now_min=minute)
        return {**base, "ok": True, "outcome": "rising_war", "state": "succeeded", "war_id": war}
    insiders = _insider_backers(conn, plot, members, day)
    if len(insiders) < MIN_COUP_INSIDERS:
        if _truce_blocks_rising(conn, plot, members, day):
            return {**base, "reason": "truce_holds", "deferred": True,
                    "message": "The truce holds, and no palace insiders can seize the keep for you."}
        return {**base, "reason": "no_insiders", "deferred": True,
                "message": "A palace coup needs at least two sworn insiders in the target's castle or vassal ranks."}
    if target_is_player:
        return {**base, "reason": "needs_scene", "deferred": True}
    if roll < p:
        return _win(conn, plot, day, "rising", "coup", events_out)
    return _fail(conn, plot, day, "coup_failed", events_out)


def _defied(conn, plot: dict, members: list[dict], day: int, events_out=None) -> dict:
    """The lord (or his marshal's host) held against the turning bloc: the councillors have openly refused fealty; a
    landed backer's claim war follows if one can be fought, else the plot is over and found out."""
    target, minute = str(plot["target_id"]), day * 1440 + 21 * 60
    for m in members:
        if m["role"] != "leader" and _member_depose_job(conn, plot, m) == "council":
            _refused_fealty(conn, m["cid"], target, minute)
            _rival(conn, m["cid"], target)
    war = _war_for_claim(conn, plot, members, day)
    if war:
        _merge(conn, plot["id"], outcome="council_defied", struck_min=minute, war_id=war)
        plots.set_state(conn, plot["id"], "succeeded", now_min=minute)
        return {"ok": True, "outcome": "council_defied", "state": "succeeded", "plot_id": plot["id"], "war_id": war}
    return _fail(conn, plot, day, "council_defied", events_out)


def answer_council_turning(conn, player_id: str, plot_id: str, choice: str) -> dict:
    """The player's chip answer to a ripe council-turning ultimatum: 'yield_crown' (the seat passes through
    enact_deposition) or 'defy_council' (the bloc has openly broken with him - _defied)."""
    out = {"ok": False, "outcome": "", "reason": "", "lines": [], "succession": None, "game_over": None}
    plot = plots.get_plot(conn, plot_id)
    if not plot or plot.get("kind") != KIND or plot.get("aim") != "council" or plot["target_id"] != str(player_id or ""):
        return {**out, "reason": "no_such_ultimatum"}
    d = _detail(plot)
    if plot["state"] != "ripe" or not int(d.get("ultimatum_day") or 0) or d.get("outcome"):
        return {**out, "reason": "no_ultimatum_standing"}
    if choice not in ("yield_crown", "defy_council"):
        return {**out, "reason": "unknown_choice"}
    if not _ultimatum_stands(conn, plot):
        return {**out, "reason": "no_ultimatum_standing"}
    day = _day(conn)
    if choice == "yield_crown":
        res = enact_deposition(conn, plot, day, cause="council_turning")
        if not res.get("ok"):
            return {**out, "reason": str(res.get("reason") or "failed")}
        return {**out, "ok": True, "outcome": "council_yield",
                "succession": res.get("succession"), "game_over": res.get("game_over")}
    res = _defied(conn, plot, plots.members_of(conn, plot_id), day)
    return {**out, "ok": bool(res.get("ok")), "outcome": str(res.get("outcome") or "council_defied")}


# ---------------------------------------------------------------------------------------------- the seat changes hands
def _expose_parentage(conn, claimant: str, court_id: str, minute: int) -> int:
    """The secret lover's child took the seat: the parentage becomes KNOWN at the court (the realm learns whose blood
    sits there). The child STAYS a bastard (birth_status untouched, user C8.Q1) until the church or the crown
    legitimises him. Each parent's 'Secret Child' deed is taught, 'told', to everyone housed under the court's roof
    and to the claimant. Returns souls taught."""
    from db import deeds, death_engine as de, paternity
    audience = {claimant}
    if court_id:
        try:
            from db import roster
            audience |= {str(r.get("id") or "") for r in roster.fort_roster(conn, court_id, include_dead=False, deep=True)}
        except Exception as exc:
            print(f"[plot_depose] court roster skipped: {exc}")
    new_did = ""
    if paternity._has_table(conn, "INVOLVED_IN") and paternity._has_table(conn, "Deed"):
        try:
            drow = _one(
                conn,
                "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                "WHERE r.role = 'child' AND d.ref_id = 'Secret Child' "
                "RETURN d.id ORDER BY d.id LIMIT 1",
                {"c": claimant},
            )
            new_did = (drow[0] or "").strip() if drow else ""
        except Exception:
            new_did = ""
    if not new_did and paternity._has_table(conn, "SIRED"):
        try:
            srow = _one(
                conn,
                "MATCH (:Character)-[r:SIRED]->(c:Character {id: $c}) "
                "RETURN r.deed_id ORDER BY r.deed_id LIMIT 1",
                {"c": claimant},
            )
            new_did = (srow[0] or "").strip() if srow else ""
        except Exception:
            new_did = ""
    if new_did and deeds.get(conn, new_did) is not None:
        taught = 0
        srcs = [c for c, r in deeds.involved(conn, new_did) if r in ("actor", "partner")]
        if not srcs:
            srcs = sorted(paternity.bio_parents_of(conn, claimant)) or [""]
        for par in srcs:
            for k in sorted(a for a in audience if a):
                try:
                    if k != par and deeds.learn(conn, k, new_did, "told", minute, source=par, queue=False):
                        taught += 1
                except Exception as exc:
                    print(f"[plot_depose] parentage not taught to {k}: {exc}")
        return taught
    parents = de._parents_of(conn, claimant)
    if not parents:
        return 0
    taught = 0
    for par in parents:
        others = [o for o in parents if o != par]
        for other in (others or [None]):
            did = deeds._secret_deed_id(par, {"kind": "Secret Child", "with": other}, 0)
            if deeds.get(conn, did) is None:
                continue
            for k in sorted(a for a in audience if a):
                try:
                    if k != par and deeds.learn(conn, k, did, "told", minute, source=par, queue=False):
                        taught += 1
                except Exception as exc:
                    print(f"[plot_depose] parentage not taught to {k}: {exc}")
    return taught


def _restyle_usurper(conn, claimant: str, prev_rank: int) -> None:
    """Restyle the usurper's Character.name prefix (and roles) when deposition raises their highest title tier."""
    from db import death_engine as de
    held_now = _held(conn, claimant)
    if not held_now:
        return
    tier = max((t[1] for t in held_now), key=lambda x: _TIER_RANK.get(x, 0))
    if _TIER_RANK.get(tier, 0) <= int(prev_rank or 0):
        return
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.name, ''), coalesce(c.gender, 'Male'), c.roles",
               {"c": claimant})
    if not row:
        return
    name, gender, roles = str(row[0] or ""), str(row[1] or "Male"), [str(r) for r in (row[2] or [])]
    new_roles = [r for r in roles if r != "Heir"]
    for role in ("Ruler", tier):
        if role not in new_roles:
            new_roles.append(role)
    if new_roles != roles:
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": claimant, "r": new_roles})
    if not name:
        return
    styled = de._style_name(name, tier, gender)
    if styled == name:
        for w in de._STYLE_WORDS:
            if name.startswith(w + " "):
                style_m, style_f = de.TIER_STYLE.get(tier, ("Lord", "Lady"))
                style = style_m if gender == "Male" else style_f
                styled = f"{style} {name[len(w) + 1:]}".strip()
                break
    if styled and styled != name:
        conn.execute("MATCH (c:Character {id: $c}) SET c.name = $n", {"c": claimant, "n": styled})


def enact_deposition(conn, plot: dict, day_ord: int, *, cause: str = "rising", events_out: list | None = None) -> dict:
    """Transfer the plot's title from target to claimant through the existing doors (risings._success's shape):
    temperament dealt BEFORE the one transaction, titles.transfer for each title (the target's TOP title takes every
    title he holds with it, lowest tier first - a deposed Duke does not keep the council's county), the claimant's
    claims and the GOVERNS edges struck, heirs refreshed; post-commit the title deeds, the deposed man's council,
    rivalry, the winner's seat/style, and OI-2285 relocation of the deposed ruler. A secret lover's child seated
    stays a bastard and his parentage is made known. A deposed PLAYER who keeps no title delegates to
    heir.on_player_deposed (never left landless). Returns {ok, titles, new_top, claimant_cid, parentage_taught,
    succession, game_over} or {ok False, reason}."""
    from db import death_engine as de, heir, houses, life_deeds, risings, temperament, titles as titles_m
    plot = plots.get_plot(conn, plot["id"]) or plot
    d = _detail(plot)
    target, claimant, tid = str(plot["target_id"]), str(d.get("claimant_cid") or ""), str(d.get("title_id") or "")
    if not claimant or not _alive(conn, claimant) or not _alive(conn, target) or claimant == target:
        return {"ok": False, "reason": "no_claimant"}
    held = [(r[0], r[1], r[2], "") for r in _held(conn, target)]
    if tid not in {h[0] for h in held}:
        return {"ok": False, "reason": "not_held"}
    top = max(held, key=lambda r: (_TIER_RANK.get(r[1], 0), r[0]))
    ids = [h[0] for h in held] if tid == top[0] else [tid]
    title_names = [h[2] for h in held if h[0] in ids and h[2]]
    old_fort = risings._seat_fort_of(conn, top[0])
    old_prim = titles_m.primary_seat(conn, target)[0] if _is_player(conn, target) else ""
    minute = int(day_ord) * 1440 + 21 * 60
    drow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.dynasty, ''), coalesce(c.is_noble, false), c.roles",
                {"c": target})
    t_name, t_dyn, t_noble = (drow[0] or ""), (drow[1] or ""), bool(drow[2])
    t_player = "Player" in [str(r) for r in (drow[3] or [])]
    old_house = houses.house_of_row(t_dyn, t_name, t_noble, titled=True)
    crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.dynasty, ''), coalesce(c.is_noble, false)",
                {"c": claimant})
    claimant_prev_held = _held(conn, claimant)
    claimant_prev_rank = max((_TIER_RANK.get(h[1], 0) for h in claimant_prev_held), default=0)
    claimant_old_house = houses.house_of_row((crow[1] or ""), (crow[0] or ""), bool(crow[2]),
                                             titled=bool(claimant_prev_held)) if crow else ""
    allow_claimant = bool(old_house) and claimant_old_house == old_house      # read BEFORE found_for_title stamps him
    holdings = risings._holdings(conn)

    temperament.seat(conn, claimant)          # the big sheet BEFORE the transaction (Kuzu rollback-wedge law)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": claimant})
    try:
        conn.execute("BEGIN TRANSACTION")
    except Exception as exc:
        return {"ok": False, "reason": f"no_transaction: {exc}"}
    descs = []
    try:
        for t in sorted(ids, key=lambda x: (_TIER_RANK.get(next((h[1] for h in held if h[0] == x), ""), 9), x)):
            descs.append(titles_m.transfer(conn, t, claimant, "deposed", int(day_ord)))
        for t in ids:
            conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE cl", {"c": claimant, "t": t})
            conn.execute("MATCH (:Character)-[g:GOVERNS]->(t:TitleNode {id: $t}) DELETE g", {"t": t})
            de.refresh_heirs(conn, t)
        conn.execute("COMMIT")
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        print(f"[plot_depose] deposition of {target} rolled back: {exc}")
        return {"ok": False, "reason": "rolled_back"}

    for desc in descs:
        try:
            life_deeds.title_transfer(conn, desc)
        except Exception as exc:
            print(f"[plot_depose] title deed skipped: {exc}")
    for desc in descs:                         # on_transferred itself leaves the player his council (never on_lord_gone
        titles_m.on_transferred(conn, desc)    # for a 'Player'); the new holder's old council_of is cleared either way
    _rival(conn, target, claimant)
    new_held = risings._holdings_of(conn, claimant)
    new_top = max(new_held, key=lambda x: (_TIER_RANK.get(x[1], 0), x[0]))[0] if new_held else top[0]
    risings._move_into_seat(conn, claimant, new_top)
    taught = 0
    if d.get("secret_child_claim"):
        taught = _expose_parentage(conn, claimant, str(plot.get("court_id") or ""), minute)
    _merge(conn, plot["id"], outcome={"council_turning": "council_yield", "coup": "coup"}.get(cause, "coup"),
           struck_min=minute, enacted=cause)
    plots.set_state(conn, plot["id"], "succeeded", now_min=minute)
    out = {"ok": True, "titles": ids, "claimant_cid": claimant, "parentage_taught": taught, "succession": None,
           "game_over": None, "new_top": new_top, "cause": cause}
    remaining = _held(conn, target)
    if t_player and not remaining:
        dep = heir.on_player_deposed(conn, target, t_name, old_house, {"cid": claimant}, int(day_ord),
                                     title_names=title_names, allow_claimant=allow_claimant)
        out["succession"] = dep.get("succession")
        if dep.get("game_over"):
            out["game_over"] = dep["game_over"]
    risings._tidy_after(conn, target, claimant, held, holdings)
    _restyle_usurper(conn, claimant, claimant_prev_rank)
    if not remaining:
        risings._relocate_deposed(conn, None, target, old_fort, int(day_ord), usurper=claimant)
    elif t_player and old_prim and old_prim in ids:
        rem_top = max(remaining, key=lambda x: (_TIER_RANK.get(x[1], 0), x[0]))[0]
        risings.relocate_player_seat(conn, target, rem_top, int(day_ord))
    return out


# ---------------------------------------------------------------------------------------------- the weekly court pass
def _motive(conn, actor: str, target: str, facts: dict) -> int:
    """Off-screen-safe motive of `actor` against `target` (facts: claim / heir / rival / fealty / kin_secret /
    pressure / traits). Pure over the pre-fetched facts."""
    s = 0
    if facts.get("claim"):
        s += 22 + (16 if facts.get("kin_secret") else 0)
    if facts.get("heir") and facts["traits"] & {"Ambitious", "Schemer"}:
        s += 18
    if facts.get("rival"):
        s += 20
    if facts.get("fealty"):
        s += 22
    s += int(max(0.0, facts.get("pressure", 0.0) - 30.0) * 0.45)
    mods = {"Ambitious": 16, "Schemer": 14, "Vengeful": 10, "Deceitful": 8, "Arrogant": 6, "Content": -22, "Loyal": -20,
            "Honest": -12, "Just": -10, "Craven": -10}
    return s + sum(v for k, v in mods.items() if k in facts["traits"])


C8_CATCHUP_MAX_DAYS = 120       # as court_plots: never replay more than ~4 months in one pass


def c8_daily(conn, day_ord: int, events_out: list | None = None) -> dict:
    """The tick's ONE door for the C8 off-screen passes: replay each missed day (cursor
    GameState.c8_plots_day) through weekly_pass (depose) and plot_betray.daily_pass. Both gate their
    genesis on day_ord % 7, so without the replay a clock jump over that day would skip the week.
    0 = never stamped: run today only (a load, not a replay of history)."""
    out = {"days": 0}
    if not conn.__dict__.get("_sov_ddl_c8_plots"):
        try:
            conn.execute("ALTER TABLE GameState ADD c8_plots_day INT64 DEFAULT 0")
        except Exception:
            pass                            # already there (schema.ensure_migrations carries it)
        conn.__dict__["_sov_ddl_c8_plots"] = True
    row = _rows(conn, "MATCH (g:GameState) RETURN coalesce(g.c8_plots_day, 0)")
    if not row:
        return out
    last, today = int(row[0][0] or 0), int(day_ord)
    if last >= today:
        return out
    start = max(last + 1, today - C8_CATCHUP_MAX_DAYS + 1) if last > 0 else today
    for d in range(start, today + 1):
        try:
            weekly_pass(conn, d, events_out)
        except Exception as exc:
            print(f"[c8] depose pass day {d} skipped: {exc}")
        try:
            from db import plot_betray
            plot_betray.daily_pass(conn, d, events_out)
        except Exception as exc:
            print(f"[c8] betray pass day {d} skipped: {exc}")
        conn.execute("MATCH (g:GameState) SET g.c8_plots_day = $d", {"d": d})
        out["days"] += 1
    return out


STALE_WEEKS = 26                 # as court_plots: an off-screen plot that never found its moment dies
SOUND_OUT_PER_WEEK = 2           # souls a leader sounds out in a week (one or two, as C4's recruit step asks one)


class _LeakView:
    """The few reads court_plots._leak_p makes of its snapshot (trait / kin / friend / skill), lazily from the graph,
    so the depose plots' weekly leak is the SAME maths as every other off-screen plot's: no second formula."""

    def __init__(self, conn):
        self.conn = conn
        self.friend: set = set()
        self._traits: dict[str, set] = {}
        self._kin: dict[tuple, bool] = {}

    def trait(self, cid, name) -> bool:
        if cid not in self._traits:
            self._traits[cid] = _traits(self.conn, cid)
        return name in self._traits[cid]

    def kin(self, a, b) -> bool:
        key = (a, b)
        if key not in self._kin:
            self._kin[key] = bool(_one(self.conn, "MATCH (a:Character {id: $a})-[:IS_PARENT_OF]-(b:Character {id: $b}) RETURN a.id",
                                       {"a": a, "b": b}))
        return self._kin[key]

    def skill(self, cid, name) -> int:
        return _intrigue(self.conn, cid) if name == "intrigue" else 0


def _gaoled(conn, cids, day_ord: int) -> set:
    try:
        from db import plot_keep
        return plot_keep.gaoled_ids(conn, list(cids), day_ord)
    except Exception:
        return set()


def _sound_out_pool(conn, plot: dict) -> list[str]:
    """Souls a leader of this plot may sound out: the target's councillors and the holders of titles under his."""
    target = str(plot["target_id"])
    out = {str(r[0]) for r in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $t AND "
                                          "coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"t": target})}
    out |= {str(r[0]) for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode)-[:DE_FACTO_VASSAL_OF]->(:TitleNode)<-[:HOLDS_TITLE]-"
              "(t:Character {id: $t}) WHERE coalesce(c.is_dead, false) = false RETURN DISTINCT c.id ORDER BY c.id", {"t": target})}
    return sorted(out)


def _offscreen_step(conn, p: dict, day_ord: int, now: int, events_out=None) -> str:
    """One WEEKLY step of an off-screen (c4_plot) depose plot, which C4's loop leaves alone (it knows only kill /
    undermine). Returns 'gone' (abandoned or found out: the plot is over) or ''.
      abandon  a dead / gaoled leader or target, a vanished seat, or STALE_WEEKS old;
      leak     every mouth rolls its week (court_plots._leak_p, the same maths: more mouths, more risk) against the
               court's watch; a leak is handed to the exposure door (the ruler learns, counterplay decides);
      sound out one or two eligible souls by rule_supporter_answer: a pledge joins as a supporter (supporter_job_for),
               an informer exposes the plot through the same door, a refusal is silent (asked: not again for 30 days).
    Keyed on (plot, week): replaying a missed day changes nothing."""
    from db import court_plot_outcomes, court_plots, plot_schemes
    pid, leader, target = p["id"], str(p["leader_id"]), str(p["target_id"])
    week = int(day_ord) // 7
    d = _detail(p)
    if int(d.get("wk_step") or 0) >= week:
        return ""
    d = _merge(conn, pid, wk_step=week)
    p = plots.get_plot(conn, pid) or p
    weeks_old = (now - int(p["started_min"])) // (7 * 1440)
    held_ids = {r[0] for r in _held(conn, target)} if _alive(conn, target) else set()
    if (not _alive(conn, leader) or not _alive(conn, target) or leader in _gaoled(conn, [leader, target], day_ord)
            or str(d.get("title_id") or "") not in held_ids or weeks_old >= STALE_WEEKS):
        plots.set_state(conn, pid, "abandoned", now_min=now)
        return "gone"
    members = plots.members_of(conn, pid)
    ctx = plot_schemes._court_ctx(conn, p, day_ord)
    watch = int(ctx.get("watch") or 0)
    view = _LeakView(conn)
    for m in members:
        if not _alive(conn, m["cid"]):
            continue
        if h01(f"depose_leak|{pid}|{m['cid']}|{week}") < court_plots._leak_p(view, m, p, watch):
            try:
                court_plot_outcomes.resolve_exposure(conn, plots.get_plot(conn, pid) or p, members, ctx, day_ord,
                                                     informer_cid="", after_strike=False, events_out=events_out)
            except Exception as exc:
                print(f"[plot_depose] leak exposure skipped: {exc}")
            return "gone"
    # ---- sound out
    asked = dict(d.get("asked") or {})
    taken = {m["cid"] for m in members} | {target, str(d.get("claimant_cid") or "")}
    pool = [c for c in _sound_out_pool(conn, p) if c not in taken and _alive(conn, c) and _adult(conn, c, day_ord)
            and not _is_player(conn, c) and int(asked.get(c) or 0) + ASK_COOLDOWN_DAYS <= int(day_ord)]
    shut = _gaoled(conn, pool, day_ord)
    pool = [c for c in pool if c not in shut]
    pool.sort(key=lambda c: (h01(f"depose_pick|{pid}|{c}|{week}"), c))
    for cand in pool[:SOUND_OUT_PER_WEEK]:
        asked[cand] = int(day_ord)
        verdict = rule_supporter_answer(conn, p, cand, day_ord)
        if verdict == "pledge":
            plots.add_member(conn, pid, cand, "supporter", job=supporter_job_for(conn, p, cand), since_min=now,
                             place_id=str(p.get("court_id") or ""))
        elif verdict == "inform":
            _merge(conn, pid, asked=asked)
            try:
                court_plot_outcomes.resolve_exposure(conn, plots.get_plot(conn, pid) or p, plots.members_of(conn, pid),
                                                     ctx, day_ord, informer_cid=cand, after_strike=False,
                                                     events_out=events_out)
            except Exception as exc:
                print(f"[plot_depose] informer exposure skipped: {exc}")
            return "gone"
    _merge(conn, pid, asked=asked)
    return ""


def weekly_pass(conn, day_ord: int, events_out: list | None = None) -> dict:
    """The off-screen court pass for depose plots (call weekly, day_ord % 7 == 0; idempotent per day through
    last_step_min): (1) GENESIS - claimants and first-in-line heirs of an NPC ruler whose motive clears
    MOTIVE_THRESHOLD roll a keyed chance to begin one; (2) every ripe off-screen depose plot whose hand is not busy
    ripens and strikes when its strength clears the guard by STRIKE_MARGIN, or - long ripe and the leader bold - within
    5 of it. Never in the player's own keep (those souls choose by the model, C2), never against the player by rule,
    never started by the player. Returns {'started': n, 'struck': n, 'abandoned': n}."""
    stats = {"started": 0, "struck": 0, "abandoned": 0}
    if int(day_ord) % 7 != 0:
        return stats
    try:
        from db import court_plots
        player, excluded = court_plots.excluded_forts(conn)
    except Exception:
        player, excluded = "", set()
    now = int(day_ord) * 1440 + 12 * 60
    week = int(day_ord) // 7
    from db import plot_schemes, risings
    # ---- 1. genesis
    rulers = {}
    for cid, tid, tier in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE coalesce(c.is_dead, false) = false "
                                       "AND NOT 'Player' IN c.roles RETURN c.id, t.id, t.tier ORDER BY c.id, t.id"):
        rulers.setdefault(cid, []).append((tid, tier or "Count"))
    all_tids = sorted({t for v in rulers.values() for t, _ in v})
    claim_rows = _claims_on(conn, all_tids, day_ord)
    heir_rows = [(str(c), str(t)) for c, t in _rows(
        conn, "MATCH (c:Character)-[r:HEIR_TO]->(t:TitleNode) WHERE r.line_of_succession <= 2 AND "
              "coalesce(c.is_dead, false) = false RETURN c.id, t.id ORDER BY c.id, t.id")] if all_tids else []
    holder = {t: cid for cid, v in rulers.items() for t, _ in v}
    cands: dict[tuple, dict] = {}
    for c, t, k in claim_rows:
        if holder.get(t):
            cands.setdefault((c, holder[t], t), {})["claim"] = True
    for c, t in heir_rows:
        if holder.get(t):
            cands.setdefault((c, holder[t], t), {})["heir"] = True
    # a councillor, a vassal and an adult kingmaker may each be moved to act (eligible_depose_aims decides what they
    # may press): the same motive scoring, so it is the grudge, the rivalry and the realm's pressure that move them.
    top_tid_of = {cid: max(v, key=lambda r: (_TIER_RANK.get(r[1], 0), r[0]))[0] for cid, v in rulers.items()}
    for c, who in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') <> '' AND "
                              "coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                              "RETURN c.id, c.council_of ORDER BY c.id"):
        if who in top_tid_of and c != who:
            cands.setdefault((str(c), str(who), top_tid_of[who]), {})["councillor"] = True
    for v, l in (_rows(conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) WHERE a.id IN $i AND b.id IN $i "
                             "RETURN a.id, b.id ORDER BY a.id, b.id", {"i": all_tids}) if all_tids else []):
        hv, hl = holder.get(str(v)), holder.get(str(l))
        if hv and hl and hv != hl and top_tid_of.get(hl) == str(l):
            cands.setdefault((hv, hl, str(l)), {})["vassal"] = True
    minors: dict[str, list] = {}
    for c, t, k in claim_rows:                          # a minor's / a secret child's claim wants an adult hand
        if holder.get(t) and (not _adult(conn, c, day_ord) or _is_secret_child(conn, c)):
            minors.setdefault(c, []).append(t)
    if minors:
        from db import paternity
        parent_rows = list(_rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) WHERE c.id IN $i AND "
                                       "coalesce(p.is_dead, false) = false AND NOT 'Player' IN p.roles "
                                       "RETURN p.id, c.id ORDER BY p.id, c.id", {"i": sorted(minors)}))
        if paternity._has_table(conn, "SIRED"):
            parent_rows.extend(_rows(conn, "MATCH (p:Character)-[:SIRED]->(c:Character) WHERE c.id IN $i AND "
                                           "coalesce(p.is_dead, false) = false AND NOT 'Player' IN p.roles "
                                           "RETURN p.id, c.id ORDER BY p.id, c.id", {"i": sorted(minors)}))
        for par, ch in parent_rows:
            for t in minors[str(ch)]:
                cands.setdefault((str(par), holder[t], t), {})["claim"] = True
    if cands:
        actors = sorted({k[0] for k in cands} | {k[1] for k in cands})
        traits = {str(r[0]): {str(t) for t in ((r[1] or []) + (r[2] or []))} for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $i RETURN c.id, c.visible_traits, c.hidden_traits", {"i": actors})}
        rivals = {(str(a), str(b)) for a, b in _rows(
            conn, "MATCH (a:Character)-[:IS_RIVAL]->(b:Character) WHERE a.id IN $i AND b.id IN $i RETURN a.id, b.id", {"i": actors})}
        fealty = {(str(v), str(l)) for v, l in _rows(
            conn, "MATCH (v:Character)-[:INVOLVED_IN {role: 'vassal'}]->(d:Deed {kind: 'refused_fealty'})"
                  "<-[:INVOLVED_IN {role: 'lord'}]-(l:Character) WHERE v.id IN $i AND l.id IN $i RETURN v.id, l.id", {"i": actors})}
        try:
            from db import finance_engine
            pres = (finance_engine._load_state(conn) or {}).get(risings.STATE_KEY) or {}
        except Exception:
            pres = {}
        led = {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:IN_PLOT]->(p:PlotNode) WHERE p.state IN ['brewing', 'ripe'] "
                                              "AND p.kind = 'depose' RETURN c.id ORDER BY c.id")}
        for (c, tgt, tid), f in sorted(cands.items()):
            if c in led or c == player or tgt == player or c == tgt:
                continue
            topr = max(rulers[tgt], key=lambda r: (_TIER_RANK.get(r[1], 0), r[0]))
            facts = {**f, "traits": traits.get(c, set()), "rival": (c, tgt) in rivals, "fealty": (c, tgt) in fealty,
                     "kin_secret": _is_secret_child(conn, c),
                     "pressure": float((pres.get(topr[0]) or {}).get("v") or 0.0)}
            sc = _motive(conn, c, tgt, facts)
            if sc < MOTIVE_THRESHOLD or h01(f"depose_gen|{c}|{tgt}|{week}") >= min(0.35, (sc - 40) / 120.0):
                continue
            if not _adult(conn, c, day_ord):
                continue
            if plot_schemes.court_of_soul(conn, tgt) in excluded or plot_schemes.court_of_soul(conn, c) in excluded:
                continue
            # what he may press (his own rising, a council turning with a seat at the board, a vassals' break, a
            # kingmaker's claimant) is eligible_depose_aims's; a keyed pick among them
            opts = [o for o in eligible_depose_aims(conn, c, tgt, day_ord) if o["title_id"] == topr[0]]
            if not opts:
                continue
            o = opts[int(h01(f"depose_aim|{c}|{tgt}|{week}") * len(opts)) % len(opts)]
            if begin_depose(conn, c, tgt, aim=o["aim"], title_id=topr[0], claimant_cid=o["claimant_cid"], now_min=now):
                stats["started"] += 1
                led.add(c)
    # ---- 2. ripen and strike (off-screen plots only)
    for p in _depose_rows(conn, ACTIVE):
        d = _detail(p)
        if d.get("c2_plot") or p["court_id"] in excluded or p["target_id"] == player:
            continue
        if int(p.get("last_step_min") or 0) // 1440 >= int(day_ord) and p["state"] == "ripe":
            continue
        if _offscreen_step(conn, p, int(day_ord), now, events_out) == "gone":
            stats["abandoned"] += 1
            continue
        plots.step_plot(conn, p["id"], now)
        p = plots.get_plot(conn, p["id"])
        if p["state"] != "ripe":
            continue
        strength, guard = recompute_strength(conn, p["id"], day_ord)
        weeks = (now - int(p["started_min"])) // (7 * 1440)
        tr = _traits(conn, p["leader_id"])
        go = strength >= guard + STRIKE_MARGIN or (weeks >= IMPATIENT_WEEKS and (
            strength >= guard - 5 or bool(tr & {"Impatient", "Wrathful", "Brave"})))
        if not go:
            continue
        res = strike_depose(conn, p["id"], now, events_out=events_out)
        if res.get("ok"):
            stats["struck"] += 1
        elif res.get("state") == "abandoned":
            stats["abandoned"] += 1
    return stats
