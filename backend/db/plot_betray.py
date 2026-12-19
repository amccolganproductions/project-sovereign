"""Epic C Phase C8 Part 4: the BETRAY plot - selling a lord's secrets by letter, and opening a gate in a siege.

A betray plot is a PlotNode(kind='betray') in the ONE store (db/plots.py), stepped by the engines that already step every
plot: C2 in the player's keep (plot_leaks daily, the model's intents), C4 off-screen (court_plots weekly). This module
adds the KIND and nothing else: no stepping engine, no decision call, no war system, no letter path of its own.
  - sell_secrets: a soul with something on his lord (a secret deed he KNOWS, or figures he sees from a seat at the
    table) sells it to a rival ruler BY LETTER. The letter is a real post_engine ItemNode (a sealed instrument, the
    body model-written when a model writes it, else a sealed packet between two NPCs), rides the road like any letter,
    and can be read or taken on the way. Whoever other than the seller reads or seizes it learns the sold_secret deed
    (it rides in the letter's deed_ids) and the traitor is found out. The buyer learns the sold secrets, and the
    figures at REAL tier, only when HE reads it (speed of word); his payment rides back as a second letter and the coin
    moves (purse.transfer, exact) only when THAT lands.
  - open_gate: only while a siege on that very fort stands. The traitor unbars a gate: strength against the lord's
    guard. Success stamps sg['gate_opened'] on the WarNode, which war_engine._resolve_assault reads (+0.25 on the
    outer-wall breach, user c8.1) and war_leaguer turns into an interactive fight at the hall doors when the lord is
    home. Failure: caught at the postern, the plot is found out (the court's exposure door).
strike_betray is the ONE strike entry the dispatchers call. No canned voice text is written here: a soul's words in a
letter are the model's; the only fixed text is the plain terms line of a payment (an instrument, not a voice).

Kuzu laws kept: every CREATE writes every STRING column, no ASC-less LIMIT, no correlated EXISTS, batched reads, one
transaction block per write set, coin only through purse.transfer.
"""
from __future__ import annotations

import json

from db import plots
from db import plot_depose as pd
from db.risings import h01

_rows, _one = plots._rows, plots._one

KIND = "betray"
AIMS = ("sell_secrets", "open_gate")
ACTIVE = ("brewing", "ripe")
LIVE = ("brewing", "ripe", "struck")

RIPE_DAYS_KEEP_SELL = 4          # an NPC in the keep gathers figures and the pages before writing
RIPE_DAYS_OFF_SELL = 14          # off-screen: two weekly ticks
RIPE_DAYS_GATE_KEEP = 3          # fast enough to matter inside a siege, long enough for a watchful spymaster
RIPE_DAYS_GATE_OFF = 7           # off-screen: one weekly tick

PRICE_PER_DEED, PRICE_INTEL, PRICE_MIN, PRICE_MAX = 24, 48, 24, 180
MAX_SECRETS = 3
HATRED_OPINION = -60             # pure hatred sells for nothing if the buyer cannot pay
GATE_MOTIVE_OPINION = -35
GATE_GUARD_BASE, LOYAL_MARSHAL_GUARD = 20, 8
BUYER_PAYS_P = 0.85              # a solvent buyer pays by a keyed rule (haggling, distrust)
SELLER_GEN_P, SELLER_OPINION = 0.04, -35
GATE_GEN_P = 0.12

# a soul at a fort's gate: officers, guards, household knights, porters, the lord's council
GATE_ROLE_TOKENS = ("marshal", "castellan", "captain", "guard", "knight", "porter", "steward", "constable", "gate",
                    "chancellor", "spymaster", "councillor", "reeve")
INTEL_ROLE_TOKENS = ("marshal", "castellan", "captain", "steward", "chancellor", "spymaster", "clerk", "knight",
                     "councillor", "treasurer", "reeve")

_OFFER_KEYS = ("buyer_cid", "buyer_tid", "target_tid", "secret_deed_ids", "sell_intel", "intel_snap", "price_d",
               "offer_letter_id", "pay_letter_id", "paid", "war_id", "attacker_tid", "attacker_cid", "bribe_d")


# ---------------------------------------------------------------------------------------------- small reads
def _detail(plot) -> dict:
    return pd._detail(plot)


def _fresh_detail(**over) -> dict:
    d = {"buyer_cid": "", "buyer_tid": "", "target_tid": "", "secret_deed_ids": [], "sell_intel": False,
         "intel_snap": None, "price_d": 0, "offer_letter_id": "", "pay_letter_id": "", "paid": False,
         "war_id": "", "attacker_tid": "", "attacker_cid": "", "bribe_d": 0, "letter_body": "", "outcome": ""}
    d.update(over)
    return d


def _merge(conn, plot_id: str, **kw) -> dict:
    return pd._merge(conn, plot_id, **kw)


def _player_id(conn) -> str:
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")
    return str(row[0]) if row else ""


def _roles(conn, cid: str) -> list[str]:
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.council_of, '')", {"c": str(cid or "")}) if cid else None
    return [str(r).strip().lower() for r in ((row[0] or []) if row else [])]


def _council_of(conn, cid: str) -> str:
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')", {"c": str(cid or "")}) if cid else None
    return str(row[0] or "") if row else ""


def _court(conn, cid: str) -> str:
    from db import plot_schemes
    return str(plot_schemes.court_of_soul(conn, cid) or "")


def _top_tid(conn, cid: str) -> str:
    top = pd._top_title(conn, cid)
    return str(top[0]) if top else ""


def _has_token(roles, tokens) -> bool:
    return any(tok in r for r in roles for tok in tokens)


def _opinion(conn, a: str, b: str) -> int:
    row = _one(conn, "MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) RETURN o.score", {"a": a, "b": b})
    return int(row[0] or 0) if row else 0


def _purse_src(conn, tid: str, cid: str):
    """The buyer's purse: his top title's chest, else his own pocket."""
    return ("title", tid) if tid else ("char", cid)


def _balance(conn, src) -> int:
    try:
        from db import purse
        return int(purse.balance(conn, src) or 0)
    except Exception:
        return 0


def _name(conn, cid: str) -> str:
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": str(cid or "")}) if cid else None
    return str(row[0] or "") if row else ""


def _now(conn, now_min: int = 0) -> int:
    return int(now_min) if now_min else pd._day(conn) * 1440


# ---------------------------------------------------------------------------------------------- what may be sold
def sellable_secrets(conn, seller_cid: str, target_cid: str) -> list[str]:
    """Real Deed ids the seller KNOWS of the target (or his house): the secret shameful deeds and secret plots, newest
    first, severest first, at most MAX_SECRETS. Truthful by construction - only deeds the seller holds, never invented.
    The seller's own deeds are never offered (blackmail's rule: a doer or abettor is not a knower)."""
    try:
        from db import blackmail
        rows = blackmail.blackmailable_deeds(conn, seller_cid, target_cid)
    except Exception as exc:
        print(f"[plot_betray] sellable secrets skipped: {exc}")
        return []
    rows = sorted(rows, key=lambda r: (-int(r.get("severity") or 1), str(r.get("deed_id"))))
    return [str(r["deed_id"]) for r in rows][:MAX_SECRETS]


def has_intel_access(conn, seller_cid: str, target_cid: str) -> bool:
    """True when the seller sits where the figures are seen: the target's council, a clerk / steward / marshal /
    spymaster / household knight of his, or a vassal under his banner."""
    if not seller_cid or not target_cid:
        return False
    if _council_of(conn, seller_cid) == target_cid:
        return True
    if _has_token(_roles(conn, seller_cid), INTEL_ROLE_TOKENS) and _court(conn, seller_cid) == _court(conn, target_cid):
        return True
    tt = _top_tid(conn, target_cid)
    return bool(tt and _one(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode)-[:DE_FACTO_VASSAL_OF]->(t:TitleNode {id: $t}) RETURN t.id",
        {"c": seller_cid, "t": tt}))


def rival_buyers_of(conn, target_cid: str, *, exclude=()) -> list[str]:
    """Rulers who are rivals of the target (IS_RIVAL either way), living and landed, by id."""
    out: list[str] = []
    ex = set(exclude) | {target_cid}
    for q in ("MATCH (t:Character {id: $t})-[:IS_RIVAL]->(b:Character)-[:HOLDS_TITLE]->(:TitleNode) "
              "WHERE coalesce(b.is_dead, false) = false RETURN DISTINCT b.id ORDER BY b.id LIMIT 6",
              "MATCH (b:Character)-[:IS_RIVAL]->(t:Character {id: $t}), (b)-[:HOLDS_TITLE]->(:TitleNode) "
              "WHERE coalesce(b.is_dead, false) = false RETURN DISTINCT b.id ORDER BY b.id LIMIT 6"):
        for (b,) in _rows(conn, q, {"t": target_cid}):
            if str(b) not in ex and str(b) not in out:
                out.append(str(b))
    return sorted(out)


def price_for(n_secrets: int, sell_intel: bool, *, hatred: bool = False, buyer_poor: bool = False) -> int:
    """24d a secret, 48d for the figures, clamped 24..180; pure hatred with a buyer who cannot pay sells for nothing."""
    if hatred and buyer_poor:
        return 0
    return max(PRICE_MIN, min(PRICE_MAX, PRICE_PER_DEED * int(n_secrets) + (PRICE_INTEL if sell_intel else 0)))


# ---------------------------------------------------------------------------------------------- sieges and gates
def active_siege_on_fort(conn, fort_id: str) -> dict | None:
    """The raging war whose siege stands before `fort_id`, or None. The fort a siege sits before is
    sg['target_loc'] (a Tier-A order's) else the goal county's fort (war_engine._county_fort) - a siege blob never
    names a 'fort_id'. -> {war_id, attacker_tid, defender_tid, goal_title, attacker_cid, defender_cid, player}."""
    if not fort_id:
        return None
    from db import war_engine as we
    for w in we.active_wars(conn):
        if w.get("status") != "raging":
            continue
        det = we._det(w.get("detail"))
        sg = det.get("siege") or {}
        if not sg.get("invest_day") or sg.get("fallen_day"):
            continue
        target = str(sg.get("target_title") or w["goal_title"])
        fort = str(sg.get("target_loc") or we._county_fort(conn, target) or "")
        if fort != str(fort_id):
            continue
        from db import titles
        dl = int(sg["days_left"]) if sg.get("days_left") is not None else None
        return {"war_id": str(w["id"]), "attacker_tid": str(w["attacker_title"]), "defender_tid": str(w["defender_title"]),
                "goal_title": str(w["goal_title"]), "attacker_cid": str(titles._holder(conn, w["attacker_title"]) or ""),
                "defender_cid": str(_lord_of(conn, fort_id)), "player": bool(sg.get("player")),
                "ration_tier": str(sg.get("ration_tier") or ""), "days_left": dl,
                "larder_empty": bool(sg.get("larder_empty")) or (dl is not None and dl <= 0),
                "invest_day": int(sg.get("invest_day") or 0), "supply": sg.get("supply")}
    return None


def _lord_of(conn, fort_id: str) -> str:
    try:
        from db import household_roles
        return str(household_roles.lord_of_keep(conn, fort_id) or "")
    except Exception:
        return ""


def can_open_gate(conn, cid: str, fort_id: str, day_ord: int = 0) -> dict | None:
    """The siege (see active_siege_on_fort) and the soul's motive, when `cid` is a living adult inside `fort_id` with
    a hand on its gate (an officer, guard, household knight, porter or councillor) and a reason: regard of the lord at
    GATE_MOTIVE_OPINION or worse, a standing rivalry, a refused fealty, or a besieger's silver. None otherwise."""
    siege = active_siege_on_fort(conn, fort_id)
    if not siege or not pd._alive(conn, cid) or _court(conn, cid) != fort_id:
        return None
    lord = siege["defender_cid"]
    if not lord or lord == cid or (day_ord and not pd._adult(conn, cid, day_ord)):
        return None
    roles = _roles(conn, cid)
    if not (_has_token(roles, GATE_ROLE_TOKENS) or _council_of(conn, cid) == lord):
        return None
    why, op = "", _opinion(conn, cid, lord)
    if op <= GATE_MOTIVE_OPINION:
        why = "bitter"
    elif _one(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]->(b:Character {id: $b}) RETURN b.id", {"a": cid, "b": lord}):
        why = "rival"
    elif _one(conn, "MATCH (v:Character {id: $v})-[:INVOLVED_IN {role: 'vassal'}]->(d:Deed {kind: 'refused_fealty'})"
                    "<-[:INVOLVED_IN {role: 'lord'}]-(l:Character {id: $l}) RETURN d.id ORDER BY d.id", {"v": cid, "l": lord}):
        why = "forsworn"
    else:
        dl = siege.get("days_left")
        if dl is None and siege.get("supply") is not None and int(siege.get("supply") or 0) > 0:
            d_now = int(day_ord) if day_ord else (_now(conn, 0) // 1440)
            dl = max(0, int(siege.get("invest_day") or d_now) + int(siege["supply"]) - d_now)
        if (siege.get("ration_tier") == "scraping" or siege.get("larder_empty")
                or (dl is not None and int(dl) <= 0)) and op < 40:
            why = "starving"
    if not why:
        return None
    return {**siege, "why": why, "lord": lord}


# ---------------------------------------------------------------------------------------------- begin / strength
def begin_betray(conn, leader_id: str, target_id: str, *, aim: str, buyer_cid: str = "", war_id: str = "",
                 bribe_d: int = 0, now_min: int = 0, in_keep: bool = False, place_id: str = "") -> str | None:
    """Create the PlotNode(kind='betray') through plots.create_plot (the leader's secret plot_begun deed with it).
    sell_secrets: target_id is the lord whose secrets are sold, buyer_cid the rival; refused when the seller holds
    neither a sellable secret nor figures. open_gate: target_id is the defender ruler and the leader stands inside the
    fort a raging siege sits before. `in_keep` marks it c2_plot (stepped by the keep's model + plot_leaks), else
    c4_plot (the weekly court pass). -> the plot id or None (bad aim, nothing to sell, no siege, the leader already
    leads a plot, a dead soul)."""
    leader, target, buyer = str(leader_id or ""), str(target_id or ""), str(buyer_cid or "")
    if aim not in AIMS or not leader or not target or leader == target:
        return None
    if not pd._alive(conn, leader) or not pd._alive(conn, target):
        return None
    now = _now(conn, now_min)
    from db import plot_schemes
    court = plot_schemes.court_of_soul(conn, leader) or str(place_id or "")
    det = _fresh_detail()
    if aim == "sell_secrets":
        if not buyer or buyer in (leader, target) or not pd._alive(conn, buyer):
            return None
        secrets = sellable_secrets(conn, leader, target)
        intel = has_intel_access(conn, leader, target)
        if not secrets and not intel:
            return None
        buyer_tid, target_tid = _top_tid(conn, buyer), _top_tid(conn, target)
        poor = _balance(conn, _purse_src(conn, buyer_tid, buyer)) < PRICE_MIN
        price = price_for(len(secrets), intel, hatred=_opinion(conn, leader, target) <= HATRED_OPINION, buyer_poor=poor)
        det.update(buyer_cid=buyer, buyer_tid=buyer_tid, target_tid=target_tid, secret_deed_ids=secrets,
                   sell_intel=bool(intel), price_d=int(price))
        days = RIPE_DAYS_KEEP_SELL if in_keep else RIPE_DAYS_OFF_SELL
        job = "seller"
    else:
        siege = active_siege_on_fort(conn, court)
        if not siege or (war_id and siege["war_id"] != war_id) or siege["defender_cid"] != target:
            return None
        det.update(war_id=siege["war_id"], attacker_tid=siege["attacker_tid"], attacker_cid=siege["attacker_cid"],
                   bribe_d=max(0, int(bribe_d or 0)), target_tid=_top_tid(conn, target))
        days = RIPE_DAYS_GATE_KEEP if in_keep else RIPE_DAYS_GATE_OFF
        job = "gate"
    det["c2_plot" if in_keep else "c4_plot"] = True
    det["origin"] = "keep" if in_keep else "court_plot"
    pid = plots.create_plot(
        conn, kind=KIND, aim=aim, leader_id=leader, target_id=target, court_id=court, started_min=now,
        ripe_min=now + days * 1440 + int(720 * h01(f"betray_ripe|{leader}|{target}|{now // 1440}")),
        detail=det, leader_job=job, state="brewing", place_id=str(place_id or court), record_deed=True)
    if pid:
        recompute_strength(conn, pid, now // 1440)
    return pid


def recompute_strength(conn, plot_id: str, day_ord: int | None = None) -> tuple[int, int]:
    """(strength, guard), persisted. open_gate: the leader's intrigue + each backer / recruit at the gate + a
    besieger's silver, against the defender's spymaster and a loyal marshal. A sold letter has no contest: (0, 0).
    `day_ord` is the day being read (a replayed catch-up day reads ITS day, not the live clock); nothing here needs the
    clock today, the parameter keeps every caller on one footing with plot_depose.recompute_strength."""
    plot = plots.get_plot(conn, plot_id)
    if not plot or plot.get("kind") != KIND:
        return (0, 0)
    d = _detail(plot)
    if plot.get("aim") != "open_gate":
        return (0, 0)
    target, leader = str(plot["target_id"]), str(plot["leader_id"])
    members = plots.members_of(conn, plot_id)
    strength = pd._intrigue(conn, leader) + min(10, int(d.get("bribe_d") or 0) // 12)
    for m in members:
        if m["role"] == "recruit":
            strength += 10
        elif m["role"] == "supporter":
            strength += 8
    try:
        from db import officer_missions
        spy = officer_missions.seat_holder(conn, target, "spymaster")
        marshal = officer_missions.seat_holder(conn, target, "marshal")
    except Exception:
        spy, marshal = "", ""
    guard = GATE_GUARD_BASE + (pd._intrigue(conn, spy) if spy else 0)
    if marshal and marshal not in {m["cid"] for m in members}:
        guard += LOYAL_MARSHAL_GUARD
    strength = max(0, int(strength))
    conn.execute("MATCH (p:PlotNode {id: $id}) SET p.strength = $s", {"id": plot_id, "s": strength})
    return (strength, int(guard))


def set_letter_body(conn, plot_id: str, body: str) -> bool:
    """The model's drafted letter for a sell_secrets plot (the idle engine's sell_secret_letter act), kept in the plot
    until the strike seals it. A body the model did not write is never made here."""
    plot = plots.get_plot(conn, plot_id)
    if not plot or plot.get("kind") != KIND or plot.get("aim") != "sell_secrets" or not str(body or "").strip():
        return False
    _merge(conn, plot_id, letter_body=str(body).strip())
    return True


def _success_p(strength: int, guard: int) -> float:
    return max(0.10, min(0.90, 0.50 + (int(strength) - int(guard)) / 100.0))


# ---------------------------------------------------------------------------------------------- the one strike entry
def strike_betray(conn, plot_id: str, now_min: int, *, events_out: list | None = None, locations=None) -> dict:
    """THE strike entry for a betray plot. Returns {ok, outcome, state, plot_id, ...}; ok False with deferred True
    means nothing happened and the plot waits.
      sell_secrets  seals and sends the letter (dispatch_secret_letter); outcome 'sold' (state 'struck' until the buyer's
                    payment lands - 'succeeded' - or the letter is taken - 'exposed').
      open_gate     the contest at the postern (strike_open_gate); outcome 'gate_opened' (succeeded) or 'gate_caught'.
    `locations` is the live room map (unused: no betray act needs a body in a room)."""
    plot = plots.get_plot(conn, plot_id)
    base = {"ok": False, "plot_id": str(plot_id or ""), "kind": KIND}
    if not plot or plot.get("kind") != KIND:
        return {**base, "reason": "no_plot"}
    if plot["state"] == "brewing" and int(now_min) >= int(plot.get("ripe_min") or 0):
        plots.step_plot(conn, plot_id, int(now_min))
        plot = plots.get_plot(conn, plot_id)
    if plot["state"] != "ripe":
        return {**base, "reason": "not_ripe", "deferred": True}
    if _detail(plot).get("outcome"):
        return {**base, "reason": "already_struck", "deferred": True}
    if not pd._alive(conn, str(plot["leader_id"])):
        plots.set_state(conn, plot_id, "abandoned", now_min=int(now_min))
        return {**base, "reason": "gone", "state": "abandoned"}
    if plot.get("aim") == "sell_secrets":
        return dispatch_secret_letter(conn, plot_id, now_min, body=str(_detail(plot).get("letter_body") or ""),
                                      events_out=events_out)
    if plot.get("aim") == "open_gate":
        return strike_open_gate(conn, plot_id, now_min, events_out=events_out)
    return {**base, "reason": "bad_aim"}


# ---------------------------------------------------------------------------------------------- selling by letter
def _offer_blob(plot_id, seller, target, target_tid, buyer, buyer_tid, price, secrets, intel_snap, sold_did,
                preview_only=False) -> dict:
    return {"plot_id": plot_id, "seller_cid": seller, "target_cid": target, "target_tid": target_tid,
            "buyer_cid": buyer, "buyer_tid": buyer_tid, "price_d": int(price), "secret_deed_ids": list(secrets),
            "intel_snap": intel_snap, "sold_deed_id": sold_did, "preview_only": bool(preview_only)}


def sold_deed_id(plot_id: str) -> str:
    return f"deed_sold_secret_{plot_id}"


def _record_sold(conn, plot_id: str, seller: str, target: str, buyer: str, court: str, minute: int) -> str:
    from db import deeds
    did = deeds.record(conn, "sold_secret", seller, victim_id=target, beneficiary_ids=[buyer], ref_id=plot_id,
                       fort_id=court or "", minute=int(minute), deed_id=sold_deed_id(plot_id), teach_doers=True)
    return str(did or sold_deed_id(plot_id))


def _intel_snapshot(conn, seller: str, target_tid: str, court: str) -> dict | None:
    """The figures the seller sees NOW (realm_knowledge's own snapshot), with the garrison and the lord's war ambition
    where they are read from. None when there is nothing to snapshot."""
    if not target_tid:
        return None
    try:
        from db import realm_knowledge
        snap = dict(realm_knowledge.snapshot_figures(conn, target_tid) or {})
    except Exception as exc:
        print(f"[plot_betray] intel snapshot skipped: {exc}")
        return None
    return snap or None


def _letter_blob_tag(conn, lid: str, **keys):
    from db import post_engine
    lt = post_engine.load_letter(conn, lid)
    if lt is None:
        return None
    lt.update(keys)
    post_engine.save_letter(conn, lt)
    return lt


def dispatch_secret_letter(conn, plot_id: str, now_min: int, *, body: str = "", events_out: list | None = None,
                           signed: bool = True) -> dict:
    """Seal and send the sold secrets. Records the sold_secret deed (only the seller knows it at the seal), mints a
    real post_engine letter seller -> buyer (origin 'instrument', so no ambient cap drops it) carrying betray_offer and
    deed_ids [secrets..., sold_secret] - so any other reader learns the sale - and sets the plot 'struck'. `body` is the
    model's drafted letter; with none an NPC-to-NPC letter rides as a sealed packet, and a letter TO THE PLAYER waits for
    its drafted words (deferred 'needs_body'): no canned voice. To the player the offer is preview_only (the secrets
    themselves ride back once he pays) unless the price is nothing."""
    plot = plots.get_plot(conn, plot_id)
    base = {"ok": False, "plot_id": str(plot_id or ""), "kind": KIND}
    if not plot or plot.get("kind") != KIND or plot.get("aim") != "sell_secrets":
        return {**base, "reason": "no_plot"}
    if plot["state"] not in ACTIVE:
        return {**base, "reason": "not_active", "deferred": True}
    d = _detail(plot)
    seller, target, buyer = str(plot["leader_id"]), str(plot["target_id"]), str(d.get("buyer_cid") or "")
    if not buyer or not pd._alive(conn, buyer) or not pd._alive(conn, target):
        plots.set_state(conn, plot_id, "abandoned", now_min=int(now_min))
        return {**base, "reason": "gone", "state": "abandoned"}
    to_player = buyer == _player_id(conn)
    if to_player and not str(body or "").strip():
        return {**base, "reason": "needs_body", "deferred": True}
    # the secrets stay true: only deeds the seller still holds
    secrets = [x for x in sellable_secrets(conn, seller, target) if x in set(d.get("secret_deed_ids") or [])] \
        or [x for x in (d.get("secret_deed_ids") or []) if _knows(conn, seller, x)]
    intel = _intel_snapshot(conn, seller, str(d.get("target_tid") or ""), str(plot.get("court_id") or "")) \
        if d.get("sell_intel") else None
    if not secrets and not intel:
        plots.set_state(conn, plot_id, "abandoned", now_min=int(now_min))
        return {**base, "reason": "nothing_to_sell", "state": "abandoned"}
    price = int(d.get("price_d") or 0)
    minute = int(now_min)
    sold = _record_sold(conn, plot_id, seller, target, buyer, str(plot.get("court_id") or ""), minute)
    preview = bool(to_player and price > 0)
    offer = _offer_blob(plot_id, seller, target, str(d.get("target_tid") or ""), buyer, str(d.get("buyer_tid") or ""),
                        price, secrets, None if preview else intel, sold, preview_only=preview)
    from db import post_engine
    lid = post_engine.create_letter(conn, seller, buyer, str(body or "").strip(), intent="news", signed=bool(signed),
                                    origin="instrument", sent_minute=minute)
    if not lid:
        return {**base, "reason": "no_letter", "deferred": True}
    _letter_blob_tag(conn, lid, betray_offer=offer, deed_ids=([sold] if preview else list(secrets) + [sold]))
    _merge(conn, plot_id, offer_letter_id=lid, outcome="sold", struck_min=minute, secret_deed_ids=secrets,
           intel_snap=intel, preview_only=preview)
    plots.set_state(conn, plot_id, "struck", now_min=minute)
    return {**base, "ok": True, "outcome": "sold", "state": "struck", "letter_id": lid, "price_d": price}


def _knows(conn, cid: str, deed_id: str) -> bool:
    return bool(_one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id", {"c": cid, "d": deed_id}))


def attach_desk_offer(conn, letter_id: str, seller_cid: str, target_cid: str, *, secret_deed_ids=None,
                      sell_intel: bool = False, now_min: int = 0, price_d: int = 0) -> dict:
    """The player sells: his own letter (already minted through /api/letter/send, the words his) is tagged as an offer.
    Mints the plot (immediately struck: no ripening at his own desk), the sold_secret deed and the betray_offer; the
    deeds are the ones he KNOWS (never a deed he does not hold). -> {ok, plot_id, price_d, secret_deed_ids}."""
    from db import post_engine
    lt = post_engine.load_letter(conn, letter_id)
    if not lt or lt.get("sender_cid") != seller_cid:
        return {"ok": False, "reason": "no_letter"}
    buyer = str(lt.get("recipient_cid") or "")
    held = set(sellable_secrets(conn, seller_cid, target_cid))
    secrets = [x for x in (secret_deed_ids if secret_deed_ids is not None else sorted(held)) if x in held or _knows(conn, seller_cid, x)]
    intel = bool(sell_intel and has_intel_access(conn, seller_cid, target_cid))
    if not secrets and not intel:
        return {"ok": False, "reason": "nothing_to_sell"}
    minute = _now(conn, now_min)
    target_tid, buyer_tid = _top_tid(conn, target_cid), _top_tid(conn, buyer)
    price = int(price_d) if int(price_d or 0) > 0 else price_for(len(secrets), intel)
    price = max(PRICE_MIN, min(PRICE_MAX, price))
    from db import plot_schemes
    court = plot_schemes.court_of_soul(conn, seller_cid)
    det = _fresh_detail(buyer_cid=buyer, buyer_tid=buyer_tid, target_tid=target_tid, secret_deed_ids=secrets,
                        sell_intel=intel, price_d=price, offer_letter_id=letter_id, outcome="sold", origin="desk",
                        struck_min=minute)
    pid = plots.create_plot(conn, kind=KIND, aim="sell_secrets", leader_id=seller_cid, target_id=target_cid,
                            court_id=court, started_min=minute, ripe_min=minute, detail=det, leader_job="seller",
                            state="struck", place_id=court, record_deed=False)
    plot_ref = pid or f"desk_{letter_id}"
    sold = _record_sold(conn, plot_ref, seller_cid, target_cid, buyer, court, minute)
    snap = _intel_snapshot(conn, seller_cid, target_tid, court) if intel else None
    offer = _offer_blob(plot_ref, seller_cid, target_cid, target_tid, buyer, buyer_tid, price, secrets, snap, sold)
    _letter_blob_tag(conn, letter_id, betray_offer=offer, deed_ids=list(secrets) + [sold])
    if pid:
        _merge(conn, pid, intel_snap=snap)
    return {"ok": True, "plot_id": pid or "", "price_d": price, "secret_deed_ids": secrets, "sold_deed_id": sold}


def attach_player_betray_offer(conn, letter: dict, offer: dict, pid: str, now_min: int = 0) -> dict:
    """post_api's door: the lord's own letter (the words his) is tagged as a sale of what he knows of
    offer['target_cid'], at offer['price_d'] when he names one (clamped 24..180d), else the formula. He sells the
    secrets he KNOWS and, from a seat at the table, the figures. -> {ok, reason?, plot_id, price_d}."""
    lid = str((letter or {}).get("id") or "")
    target = str((offer or {}).get("target_cid") or "")
    if not lid or not target or not pd._alive(conn, target):
        return {"ok": False, "reason": "no_target"}
    return attach_desk_offer(conn, lid, pid, target, sell_intel=has_intel_access(conn, pid, target),
                             now_min=now_min, price_d=int((offer or {}).get("price_d") or 0))


def answer_betray_offer(conn, pid: str, letter_id: str, answer: str, body: str = "", now: int = 0,
                        purse_choice: str = "privy", reply_letter_id: str = "") -> dict:
    """post_api's door for the lord's chip on a sold-secret offer: 'pay' | 'spurn' | 'expose' (see answer_offer)."""
    from db import post_engine
    lt = post_engine.load_letter(conn, str(letter_id or ""))
    if not lt or not lt.get("betray_offer"):
        return {"ok": False, "reason": "not_an_offer"}
    return answer_offer(conn, lt, pid, str(answer or ""), _now(conn, now), purse_choice,
                        note=str(body or ""), reply_letter_id=str(reply_letter_id or ""))


def _plot_of(conn, blob: dict) -> dict | None:
    pid = str((blob or {}).get("plot_id") or "")
    return plots.get_plot(conn, pid) if pid else None


def _teach_buyer(conn, blob: dict, buyer: str, now_min: int) -> None:
    """The buyer reads: he learns every deed it carries, files the figures at REAL tier and the secrets in his
    realm knowledge. Idempotent."""
    from db import deeds
    day = int(now_min) // 1440
    ids = list(blob.get("secret_deed_ids") or []) + [blob.get("sold_deed_id")]
    for did in ids:
        if did:
            try:
                deeds.learn(conn, buyer, did, "letter", int(now_min), queue=False)
            except Exception as exc:
                print(f"[plot_betray] buyer learn skipped: {exc}")
    tid = str(blob.get("target_tid") or "")
    try:
        from db import realm_knowledge
        if blob.get("intel_snap") and tid:
            realm_knowledge.record_report(conn, buyer, tid, day, blob["intel_snap"])
        for did in blob.get("secret_deed_ids") or []:
            d = deeds.get(conn, did)
            if d and tid:
                realm_knowledge.record_secret(conn, buyer, tid, day, str(blob.get("target_cid") or ""),
                                              str(d.get("kind") or ""), did)
    except Exception as exc:
        print(f"[plot_betray] buyer realm knowledge skipped: {exc}")


def _pays(conn, blob: dict, buyer: str) -> tuple[bool, tuple]:
    src = _purse_src(conn, str(blob.get("buyer_tid") or ""), buyer)
    price = int(blob.get("price_d") or 0)
    ok = price > 0 and _balance(conn, src) >= price and \
        h01(f"betray_buy|{blob.get('plot_id')}|{buyer}") < BUYER_PAYS_P
    return ok, src


def _escrow_take(conn, src, amount: int, plot_id: str, day: int) -> int:
    """The price leaves the payer's purse the moment the payment letter is SEALED: it rides with the letter."""
    from db import purse
    return int(purse.transfer(conn, src, None, int(amount), "betray escrow", partial=False,
                              key=f"betray_esc|{plot_id}", day_ord=int(day)) or 0)


def _escrow_close(conn, letter: dict, to: str, now_min: int) -> int | None:
    """Close the escrow a betray_pay letter carries, ONCE: to='seller' lands the coin in the seller's purse,
    to='buyer' refunds it to the purse it left (the letter was returned or lost). Returns the coin moved to the
    seller (0 on a refund), or None when there is no open escrow (a replay, an old letter, a direct payment).
    Exact: the escrowed sum lands whole or the whole of it goes home."""
    from db import purse
    pay = (letter or {}).get("betray_pay") or {}
    amount = int(pay.get("escrow_d") or 0)
    if amount <= 0 or pay.get("escrow_state") != "held":
        return None
    if to == "seller" and not pd._alive(conn, str(pay.get("seller_cid") or "")):
        to = "buyer"          # coin never lands on a corpse: a dead seller is not paid, the buyer is refunded (C8 r2)
    pay["escrow_state"] = "released" if to == "seller" else "refunded"
    letter["betray_pay"] = pay
    try:
        from db import post_engine
        post_engine.save_letter(conn, letter)      # flag first: a replay finds it closed
    except Exception as exc:
        print(f"[plot_betray] escrow flag not saved: {exc}")
    day = int(now_min) // 1440
    plot_id = str(pay.get("plot_id") or "")
    home = (str(pay.get("src_kind") or "char"), str(pay.get("src_id") or pay.get("buyer_cid") or ""))
    moved = 0
    if to == "seller":
        moved = int(purse.transfer(conn, None, ("char", str(pay.get("seller_cid") or "")), amount, "bought court secrets",
                                   key=f"betray_land|{plot_id}", day_ord=day) or 0)
        if moved >= amount:
            return moved
    rest = amount - moved
    got = _land_coin(conn, home, rest, f"betray_home|{plot_id}", day)
    if got < rest:       # the title is gone: the buyer's pocket takes it
        _land_coin(conn, ("char", str(pay.get("buyer_cid") or "")), rest - got, f"betray_homec|{plot_id}", day)
    return moved


def settle_held_escrows(conn, seller_cid: str, now_min: int) -> int:
    """C8 r3: a pay letter that lies delivered but UNOPENED with a seller who died or left play must not strand the
    buyer's escrow (post_engine never revisits a delivered letter, and no NPC calls /api/letter). ONE helper for both
    doors (death_engine.kill's post-commit hook, plot_depose._player_falls). A dead seller: the escrow comes home to the
    buyer and the plot closes as a seller_dead (_on_returned). A living seller (a deposed lord - still his letter): he
    reads it as an NPC, so it settles as delivered to him. -> the number of letters settled."""
    seller_cid = str(seller_cid or "")
    if not seller_cid:
        return 0
    from db import post_engine
    alive = pd._alive(conn, seller_cid)
    n = 0
    try:                       # a divorce escrow addressed to him (marriage_end): same law, same two doors
        from db import marriage_end
        n += marriage_end.settle_held_escrows(conn, seller_cid, now_min)
    except Exception as exc:
        print(f"[plot_betray] divorce escrows of {seller_cid} not settled: {exc}")
    for l in post_engine.all_letters(conn):
        pay = l.get("betray_pay") or {}
        if not pay or pay.get("escrow_state") != "held" or str(pay.get("seller_cid") or "") != seller_cid:
            continue
        if l.get("state") not in ("delivered_hand", "collected", "delivered_room") or l.get("returned"):
            continue
        try:
            if alive:
                on_letter_delivered(conn, l, seller_cid, now_min)
                post_engine.set_state(conn, l, "read", drop_room="")
            else:
                _on_returned(conn, l, now_min)
            n += 1
        except Exception as exc:
            print(f"[plot_betray] held escrow of {l.get('id')} not settled: {exc}")
    return n


def _land_coin(conn, ep, amount: int, key: str, day: int) -> int:
    """Put escrowed silver at `ep`. A dead man's purse is never credited (no pence on corpses): coin bound for a
    corpse goes where death_engine sends a dead man's coin (his estate plan: kin, house head, employer, the county's
    title). A title's chest is credited as it stands (whoever holds it now). -> the pence landed."""
    from db import purse
    amount = int(amount)
    if amount <= 0:
        return 0
    if ep[0] == "char" and ep[1] and not pd._alive(conn, ep[1]):
        try:
            from db import death_engine
            row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')", {"id": ep[1]})
            places = [p for p in ((row[0] if row else ""),) if p]
            plan = death_engine._estate_plan(conn, ep[1], "", places)
            # death pays the widow/er and the children BEFORE the no-heir plan (parents, siblings, house, employer,
            # county); the marriage edge is cut at death but the widow keeps her WIDOW_OF edge
            first = [("widow", ("char", str(r[0]))) for r in _rows(
                conn, "MATCH (s:Character)-[:WIDOW_OF]->(c:Character {id: $c}) "
                      "WHERE coalesce(s.is_dead, false) = false RETURN s.id ORDER BY s.id", {"c": ep[1]})]
            try:
                from db import kin
                first += [("child", ("char", c)) for c in death_engine._living(conn, kin.children_of(conn, ep[1]))]
            except Exception as exc:
                print(f"[plot_betray] children of {ep[1]} unread: {exc}")
            plan = first + list(plan)
            shares = death_engine.estate_shares(conn, amount, plan)
        except Exception as exc:
            print(f"[plot_betray] estate of {ep[1]} unread: {exc}")
            shares = []
        landed = 0
        for rel, sep, n in shares:
            landed += int(purse.transfer(conn, None, sep, n, f"an estate ({rel}) from a dead man's escrow",
                                         key=f"{key}|{sep[1]}", day_ord=day) or 0)
        if landed < amount:
            print(f"[plot_betray] escrow {key}: {amount - landed}d found no taker beyond the corpse {ep[1]}")
        return landed
    return int(purse.transfer(conn, None, ep, amount, "betray escrow home", key=key, day_ord=day) or 0)


def _send_pay_letter(conn, blob: dict, payer: str, src, now_min: int, *, packet_for_buyer: bool = False,
                     note: str = "", reply_letter_id: str = "") -> str:
    """The payment rides back as a letter (instrument). The price is ESCROWED with it at the seal (it leaves `src` now,
    lands in the seller's purse when the letter lands, comes home if it is returned or lost); a purse that cannot cover
    it seals nothing. When `reply_letter_id` is given (player composed reply), tag that letter instead of minting a second."""
    from db import post_engine
    seller = str(blob.get("seller_cid") or "")
    amount = int(blob.get("price_d") or 0)
    plot_id = str(blob.get("plot_id") or "")
    if amount > 0 and _escrow_take(conn, src, amount, plot_id, int(now_min) // 1440) < amount:
        return ""
    if reply_letter_id:
        lid = str(reply_letter_id)
    else:
        body = note.strip() or (f"Paid: {amount}d for the page you sent." if seller == _player_id(conn) else "")
        lid = post_engine.create_letter(conn, payer, seller, body, intent="reply", signed=True, origin="instrument",
                                        reply_to=str(blob.get("offer_letter_id") or ""), sent_minute=int(now_min) or None)
    if not lid:
        if amount > 0:
            from db import purse
            purse.transfer(conn, None, src, amount, "betray escrow home", key=f"betray_home|{plot_id}",
                           day_ord=int(now_min) // 1440)
        return ""
    pay = {"plot_id": blob.get("plot_id"), "amount_d": amount, "buyer_cid": payer, "seller_cid": seller,
           "src_kind": src[0], "src_id": src[1], "packet_for_buyer": bool(packet_for_buyer),
           "escrow_d": amount, "escrow_state": "held" if amount > 0 else "",
           "sold_deed_id": blob.get("sold_deed_id"), "secret_deed_ids": list(blob.get("secret_deed_ids") or []),
           "target_cid": blob.get("target_cid"), "target_tid": blob.get("target_tid"),
           "intel_snap": blob.get("intel_snap")}
    _letter_blob_tag(conn, lid, betray_pay=pay, deed_ids=[blob.get("sold_deed_id")] if blob.get("sold_deed_id") else [])
    return lid


def _on_returned(conn, letter: dict, now_min: int) -> dict:
    """A betray letter came home to its sender (its addressee was dead): the plot is over and any escrow comes home.
    betray_offer -> outcome recipient_dead; betray_pay -> the coin is refunded, outcome seller_dead."""
    offer, pay = letter.get("betray_offer"), letter.get("betray_pay")
    plot = _plot_of(conn, offer or pay or {})
    if pay:
        _escrow_close(conn, letter, "buyer", now_min)
    if plot and plot["state"] in LIVE:
        _merge(conn, plot["id"], outcome="recipient_dead" if offer else "seller_dead")
        plots.set_state(conn, plot["id"], "abandoned", now_min=int(now_min))
    return {"event": "returned"}


def on_letter_delivered(conn, letter: dict, cid: str, now_min: int) -> dict | None:
    """A betray letter reached / was opened by `cid` (post_engine calls it for an NPC reader; post_api.read_letter for
    the player). Returns {'event': ...} or None.
      betray_offer  - the buyer: learns the secrets and files the figures (an NPC solvent buyer who is willing sends the
                      payment back as a letter; a player buyer learns only on reading, and a preview offer reveals the
                      sale only). A third reader (a snoop, a border-seizer): learns the sale from deed_ids and the
                      traitor is found out ('exposed'). A returned letter does nothing.
      betray_pay    - the seller: the coin moves NOW (purse.transfer, exact, replay-safe) and the plot succeeds; if the
                      offer was a preview the seller's full packet rides back to the player."""
    if not cid or letter.get("state") == "purloined":
        return None
    now_min = int(now_min)
    if letter.get("divorce_escrow"):          # marriage under strain: a divorce's coin rides this mail too
        from db import marriage_end
        return marriage_end.on_escrow_letter(conn, letter, cid, now_min)
    if letter.get("returned"):
        return _on_returned(conn, letter, now_min)
    offer, pay = letter.get("betray_offer"), letter.get("betray_pay")
    recipient, sender = letter.get("recipient_cid"), letter.get("sender_cid")
    if offer:
        plot = _plot_of(conn, offer)
        if cid == recipient and cid != sender:
            if offer.get("preview_only"):
                return {"event": "offer_preview"}
            _teach_buyer(conn, offer, cid, now_min)
            if cid == _player_id(conn):
                return {"event": "offer_read"}
            ok, src = _pays(conn, offer, cid)
            lid = ""
            if ok and not pd._alive(conn, str(sender or "")):
                ok = False         # the seller is dead: nobody to pay
            if ok:
                lid = _send_pay_letter(conn, offer, cid, src, now_min)
                if not lid:       # no post: the silver changes hands at once
                    _settle_payment(conn, {"plot_id": offer.get("plot_id"), "amount_d": offer.get("price_d"),
                                           "buyer_cid": cid, "seller_cid": sender, "src_kind": src[0], "src_id": src[1]},
                                    now_min)
                    return {"event": "paid_direct"}
            if plot and plot["state"] in LIVE:
                if lid:
                    _merge(conn, plot["id"], pay_letter_id=lid, delivered_min=now_min)
                else:
                    _merge(conn, plot["id"], delivered_min=now_min, outcome="unpaid")
                    plots.set_state(conn, plot["id"], "failed", now_min=now_min)
            return {"event": "delivered", "paid_letter": lid}
        if cid not in (recipient, sender):
            if plot and plot["state"] in LIVE:
                _merge(conn, plot["id"], exposed_by=cid)
                plots.set_state(conn, plot["id"], "exposed", now_min=now_min)
            return {"event": "snooped"}
        return None
    if pay:
        if cid == recipient and cid == pay.get("seller_cid"):
            res = _settle_payment(conn, pay, now_min, letter)
            if pay.get("packet_for_buyer") and res.get("paid"):
                _send_full_packet(conn, pay, now_min)     # never for an unpaid, partial or replayed payment
            return {"event": "paid", **res}
        if cid not in (recipient, sender):
            if not pd._alive(conn, str(pay.get("seller_cid") or "")):
                _escrow_close(conn, letter, "buyer", now_min)   # the seller died holding it: an heir's reading refunds the buyer
            return {"event": "snooped"}
    return None


def _settle_payment(conn, pay: dict, now_min: int, letter: dict | None = None) -> dict:
    """The payment landed. An escrowed price (it rode with the letter) lands in the seller's purse; a direct payment
    moves whole from the buyer's chest or not at all (never partial). Keyed on the plot so a replay moves it once. Paid
    in full: the plot succeeds ({'paid': True}); short or refused: outcome 'unpaid', the plot fails, no packet."""
    from db import purse
    plot_id = str(pay.get("plot_id") or "")
    plot = plots.get_plot(conn, plot_id) if plot_id else None
    if plot and _detail(plot).get("paid"):
        return {"moved": 0, "already": True, "paid": False}
    day = int(now_min) // 1440
    amount = int(pay.get("amount_d") or 0)
    moved = None
    if letter is not None and int(pay.get("escrow_d") or 0) > 0:
        moved = _escrow_close(conn, letter, "seller", now_min)
        if moved is None:
            return {"moved": 0, "already": True, "paid": False}
    if moved is None:
        src = (str(pay.get("src_kind") or "char"), str(pay.get("src_id") or pay.get("buyer_cid") or ""))
        moved = int(purse.transfer(conn, src, ("char", str(pay.get("seller_cid") or "")), amount,
                                   "bought court secrets", partial=False,
                                   key=f"betray_pay|{plot_id or pay.get('buyer_cid')}", day_ord=day) or 0)
    ok = amount <= 0 or moved >= amount
    if plot:
        if ok:
            _merge(conn, plot_id, paid=True, paid_d=moved, outcome="paid")
            if plot["state"] in LIVE:
                plots.set_state(conn, plot_id, "succeeded", now_min=int(now_min))
        else:
            _merge(conn, plot_id, outcome="unpaid")
            if plot["state"] in LIVE:
                plots.set_state(conn, plot_id, "failed", now_min=int(now_min))
    return {"moved": moved, "paid": ok}


def _send_full_packet(conn, pay: dict, now_min: int) -> str:
    """A preview offer was paid for: the seller (an NPC) sends the full packet - the secrets and the figures - to the
    player who paid. The words are a sealed packet (the seller's voice is not made up)."""
    from db import post_engine
    seller, buyer = str(pay.get("seller_cid") or ""), str(pay.get("buyer_cid") or "")
    if not seller or not buyer or seller == _player_id(conn):
        return ""
    secrets = [x for x in (pay.get("secret_deed_ids") or []) if _knows(conn, seller, x)]
    lid = post_engine.create_letter(conn, seller, buyer, "", intent="news", signed=True, origin="instrument")
    if not lid:
        return ""
    plot_id = str(pay.get("plot_id") or "")
    offer = _offer_blob(plot_id, seller, str(pay.get("target_cid") or ""), str(pay.get("target_tid") or ""), buyer, "",
                        0, secrets, pay.get("intel_snap"), str(pay.get("sold_deed_id") or ""))
    _letter_blob_tag(conn, lid, betray_offer=offer, deed_ids=list(secrets) + [offer["sold_deed_id"]])
    return lid


def answer_offer(conn, offer_letter: dict, player_id: str, choice: str, now_min: int,
                 purse_choice: str = "privy", note: str = "", reply_letter_id: str = "") -> dict:
    """The player's answer to a sold-secret offer put to him by letter (a chip, never a typed line):
      pay    - the price is escrowed with his payment letter at the seal, from his privy purse (default) or his
               treasury (`purse_choice` 'privy' | 'treasury'); it lands with the letter and the seller's full packet
               rides back; returned or lost, it comes home.
      spurn  - he lets it lie: the plot is over unpaid.
      expose - he forwards the traitor's sold_secret deed to the lord it betrays, by letter (blackmail's exposure
               letter: the lord learns on reading, and the player has told).
    An offer is answered ONCE, and only while it is open (the seller living, the plot live, nothing already paid).
    -> {ok, ...} or {ok False, reason}."""
    offer = (offer_letter or {}).get("betray_offer") or {}
    if not offer or offer_letter.get("recipient_cid") != player_id:
        return {"ok": False, "reason": "not_an_offer"}
    now_min = int(now_min)
    plot = _plot_of(conn, offer)
    if offer_letter.get("betray_answered"):
        return {"ok": False, "reason": "already_answered"}
    if plot and (plot["state"] not in LIVE or _detail(plot).get("pay_letter_id") or _detail(plot).get("paid")):
        return {"ok": False, "reason": "offer_closed"}
    if not pd._alive(conn, str(offer.get("seller_cid") or "")):
        return {"ok": False, "reason": "seller_dead"}
    if choice not in ("pay", "spurn", "expose"):
        return {"ok": False, "reason": "bad_choice"}
    if choice == "spurn":
        if plot and plot["state"] in LIVE:
            _merge(conn, plot["id"], outcome="spurned")
            plots.set_state(conn, plot["id"], "failed", now_min=now_min)
        res = {"ok": True, "outcome": "spurned", "letter_id": str(reply_letter_id or "")}
    elif choice == "expose":
        if plot and plot["state"] in LIVE:
            plots.set_state(conn, plot["id"], "exposed", now_min=now_min)
        try:
            from db import deeds, blackmail
            sdid = str(offer.get("sold_deed_id") or "")
            deeds.learn(conn, player_id, sdid, "letter", now_min, queue=False)
            if reply_letter_id:
                _letter_blob_tag(conn, str(reply_letter_id), deed_ids=[sdid] if sdid else [], blackmail_exposure=sdid, blackmail_reply="bm_exposure", blackmail_against=str(offer.get("seller_cid") or ""))
                lid = str(reply_letter_id)
            else:
                lid = blackmail.send_exposure_letter(conn, player_id, str(offer.get("target_cid") or ""), sdid, now_min, press_against=str(offer.get("seller_cid") or ""))
        except Exception as exc:
            print(f"[plot_betray] expose skipped: {exc}")
            lid = ""
        res = {"ok": True, "outcome": "exposed", "letter_id": lid or ""}
    else:
        price = int(offer.get("price_d") or 0)
        if price <= 0:
            return {"ok": False, "reason": "nothing_to_pay"}
        which = str(purse_choice or "privy").strip().lower()
        if which not in ("privy", "treasury"):
            return {"ok": False, "reason": "bad_purse"}
        if which == "treasury":
            tid = _top_tid(conn, player_id)
            if not tid:
                return {"ok": False, "reason": "no_treasury"}
            src = ("title", tid)
        else:
            src = ("char", player_id)
        if _balance(conn, src) < price:
            return {"ok": False, "reason": "cannot_pay"}
        blob = dict(offer, seller_cid=offer.get("seller_cid"), offer_letter_id=offer_letter.get("id"))
        lid = _send_pay_letter(conn, blob, player_id, src, now_min, packet_for_buyer=bool(offer.get("preview_only")), note=note, reply_letter_id=reply_letter_id)
        if not lid:
            return {"ok": False, "reason": "no_letter"}
        if plot:
            _merge(conn, plot["id"], pay_letter_id=lid)
        res = {"ok": True, "outcome": "paying", "letter_id": lid, "purse": which}
    if offer_letter.get("id"):
        offer_letter["betray_answered"] = choice
        try:
            _letter_blob_tag(conn, str(offer_letter["id"]), betray_answered=choice)
        except Exception as exc:
            print(f"[plot_betray] answer flag not saved: {exc}")
    return res


def on_letter_purloined(conn, letter: dict, now_min: int) -> None:
    """A sold-secret letter was seized off its road, out of the nook, or at a closed border: it never reaches the buyer,
    so the buyer learns nothing and pays nothing, and the plot is found out ('exposed'); a lost payment leaves the
    seller unpaid ('failed'). The thief reads it later (on_letter_delivered's third-reader branch)."""
    if letter.get("divorce_escrow"):
        from db import marriage_end
        marriage_end.on_escrow_purloined(conn, letter, int(now_min))
        return
    offer, pay = letter.get("betray_offer"), letter.get("betray_pay")
    plot = _plot_of(conn, offer or pay or {})
    if pay:
        _escrow_close(conn, letter, "buyer", int(now_min))     # lost on the road: the silver comes home
    if not plot or plot["state"] not in LIVE:
        return
    if offer:
        _merge(conn, plot["id"], outcome="intercepted")
        plots.set_state(conn, plot["id"], "exposed", now_min=int(now_min))
    elif pay:
        _merge(conn, plot["id"], outcome="pay_lost")
        plots.set_state(conn, plot["id"], "failed", now_min=int(now_min))


# ---------------------------------------------------------------------------------------------- opening the gate
def corruptible_gate_insiders(conn, fort_id: str, attacker_cid: str = "") -> list[dict]:
    """Living gate-access adults inside `fort_id` open to silver (op < 25, Greedy/Deceitful, or unpaid)."""
    if not fort_id: return []
    from db import finance_engine as fe, household_roles as hr, manpower
    siege = active_siege_on_fort(conn, fort_id)
    lord = (siege["defender_cid"] if siege else "") or _lord_of(conn, fort_id)
    ids = set(hr._fort_resident_ids(conn, fort_id)) - {str(attacker_cid or ""), str(lord or ""), str(_player_id(conn) or "")}
    if not ids: return []
    day = _now(conn, 0) // 1440
    skip = {str(r[0]) for r in _rows(
        conn, "MATCH (c:Character)-[:IN_PLOT {role: 'leader'}]->(p:PlotNode) WHERE c.id IN $ids AND p.state IN ['brewing', 'ripe'] RETURN c.id",
        {"ids": sorted(ids)})}
    try:
        from db import dungeon as _dg_pb
        _cl = set(_dg_pb.celled_cids(conn) or ())
        _hs = set(_dg_pb.house_arrest_cids(conn) or ()) & ids
        skip |= {c for c in ids if c in _cl or (c in _hs and _dg_pb.is_guarded(conn, c))}
    except Exception:
        skip |= {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) WHERE c.id IN $ids RETURN c.id", {"ids": sorted(ids)})}
    cids = sorted(ids - skip)
    if not cids: return []
    ops = {str(r[0]): int(r[1] or 0) for r in _rows(conn, "MATCH (c:Character)-[o:OPINION_OF]->(l:Character {id: $l}) WHERE c.id IN $ids RETURN c.id, o.score", {"ids": cids, "l": lord})} if lord else {}
    def_tid, fst = (siege["defender_tid"] if siege else "") or (_top_tid(conn, lord) if lord else ""), fe._load_state(conn)
    unpaid = bool((fst.get("wage_arrears") or {}).get(lord)) or (bool(def_tid) and manpower.missed_wage_months(conn, def_tid, fin_state=fst) > 0)
    out = []
    for cid, nm, roles, council, vis, hid, ph in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.name, c.roles, coalesce(c.council_of, ''), c.visible_traits, c.hidden_traits, coalesce(c.is_placeholder, false) ORDER BY c.id", {"ids": cids}):
        cid = str(cid)
        if (day and not pd._adult(conn, cid, day)) or not (_has_token([str(r).strip().lower() for r in (roles or ())], GATE_ROLE_TOKENS) or (lord and str(council or "") == lord)):
            continue
        op, tr = ops.get(cid, 0), {str(x).strip().lower() for x in list(vis or ()) + list(hid or ())}
        gr, dc = ("greedy" in tr), ("deceitful" in tr)
        if op < 25 or gr or dc or unpaid:
            out.append({"cid": cid, "name": str(nm or ""), "op": op, "greedy": gr, "deceitful": dc, "unpaid": unpaid, "placeholder": bool(ph),
                        "score": (25 - op) + (20 if gr else 0) + (20 if dc else 0) + (20 if unpaid else 0)})
    return sorted(out, key=lambda x: (-x["score"], x["cid"]))


def _is_siege_attacker(conn, siege: dict, cid: str) -> bool:
    if not siege or not cid or cid == siege.get("defender_cid"):
        return False
    if cid == siege.get("attacker_cid"):
        return True
    from db import war_engine as we
    w = we._war_now(conn, siege["war_id"])
    if not w:
        return False
    held = {str(r[0]) for r in _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"c": cid})}
    if held & set(we.side_tops(w, "attacker")):
        return True
    if pd._is_player(conn, cid):
        from db import war_leaguer as wl
        det = we._det(w.get("detail"))
        sg = det.get("siege") or {}
        fort = wl.siege_fort(conn, sg, w)
        return bool(fort and wl.siege_side(conn, w, det, sg, fort) == "attacker")
    return False


def _briber_tid(conn, siege: dict, attacker_cid: str) -> str:
    return siege["attacker_tid"] if attacker_cid == siege.get("attacker_cid") else _top_tid(conn, attacker_cid)


def offer_gate_bribe(conn, attacker_cid: str, fort_id: str, bribe_d: int, now_min: int = 0, *, insider_cid: str = "") -> dict:
    """Offer silver to a gate insider: h01 acceptance scaled by bribe, opinion, and captain.watch_factor;
    1:1 coin conserved + accept_gate_bribe() on acceptance; mints `bribery` on refusal."""
    from db import captain, deeds, purse, war_engine as we
    siege = active_siege_on_fort(conn, fort_id)
    if not siege or not attacker_cid: return {"ok": False, "reason": "No siege stands before those walls."}
    if not _is_siege_attacker(conn, siege, attacker_cid): return {"ok": False, "reason": "You are not besieging those walls."}
    wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail", {"id": siege["war_id"]})
    if we.gate_open_live(we._det(wrow[0] if wrow else "").get("siege") or {}): return {"ok": False, "reason": "The gate is already unbarred."}
    if any(p["aim"] == "open_gate" and str(_detail(p).get("war_id") or "") == siege["war_id"] for p in _betray_rows(conn, ACTIVE)):
        return {"ok": False, "reason": "A gatekeeper is already in your pay."}
    bribe, src = max(0, int(bribe_d or 0)), _purse_src(conn, _briber_tid(conn, siege, attacker_cid), attacker_cid)
    if bribe > 0 and _balance(conn, src) < bribe: return {"ok": False, "reason": "Your chest cannot bear that bribe."}
    cands = corruptible_gate_insiders(conn, fort_id, attacker_cid)
    cand = next((c for c in cands if c["cid"] == insider_cid), None) if insider_cid else (cands[0] if cands else None)
    if not cand: return {"ok": False, "reason": "No one at the gate will hear your silver."}
    try: wf = float(captain.watch_factor(conn, fort_id) or 1.0)
    except Exception: wf = 1.0
    base = 0.20 + min(0.55, bribe / 800.0) + max(-0.20, min(0.30, (25 - int(cand["op"])) / 150.0)) + (0.12 if (cand["greedy"] or cand["deceitful"]) else 0.0) + (0.12 if cand["unpaid"] else 0.0)
    p, now = max(0.05, min(0.95, base * max(0.55, min(1.25, wf)))), _now(conn, now_min)
    day = now // 1440
    if h01(f"gate_bribe_offer|{siege['war_id']}|{fort_id}|{cand['cid']}|{day}") >= p:
        did = deeds.record(conn, "bribery", attacker_cid, victim_id=cand["cid"], fort_id=fort_id, minute=now, ref_id=siege["war_id"], teach_doers=True)
        if did and siege["defender_cid"]:
            try: deeds.learn(conn, siege["defender_cid"], did, "told", now, queue=False, source=cand["cid"])
            except Exception: pass
        return {"ok": False, "refused": True, "insider_cid": cand["cid"], "deed_id": str(did or ""), "reason": "The gatekeeper spurned your silver and warned the guard."}
    pid = accept_gate_bribe(conn, cand["cid"], attacker_cid, fort_id, bribe, now_min=now, in_keep=(siege["defender_cid"] == _player_id(conn)))
    if not pid: return {"ok": False, "reason": "No gate deal could be struck."}
    paid = int(purse.transfer(conn, src, ("char", cand["cid"]), bribe, "gate bribe", partial=False, key=f"gate_bribe_offer|{pid}", day_ord=day) or 0) if bribe > 0 else 0
    if bribe > 0 and paid < bribe:
        plots.set_state(conn, pid, "abandoned", now_min=now)
        return {"ok": False, "reason": "Your chest cannot bear that bribe."}
    _merge(conn, pid, bribe_prepaid=True, bribe_paid_d=paid)
    return {"ok": True, "plot_id": pid, "insider_cid": cand["cid"], "paid_d": paid, "p": round(p, 3)}


def accept_gate_bribe(conn, cid: str, attacker_cid: str, fort_id: str, bribe_d: int, now_min: int = 0, *,
                      in_keep: bool = False) -> str | None:
    """A besieger's silver is taken: `cid`, a soul at the gate of `fort_id`, becomes the leader of an open_gate plot
    bought by `attacker_cid` (the answer - take it or not - is the soul's own, made by the caller: the model in the
    keep, the keyed rule off-screen). The besieger's chest must hold the sum. -> plot id or None."""
    siege = active_siege_on_fort(conn, fort_id)
    if not siege or not cid or not attacker_cid:
        return None
    if not _is_siege_attacker(conn, siege, attacker_cid):
        return None
    bribe, payer_tid = max(0, int(bribe_d or 0)), _briber_tid(conn, siege, attacker_cid)
    if bribe and _balance(conn, _purse_src(conn, payer_tid, attacker_cid)) < bribe:
        return None
    pid = begin_betray(conn, cid, siege["defender_cid"], aim="open_gate", war_id=siege["war_id"], bribe_d=bribe,
                       now_min=now_min, in_keep=in_keep, place_id=fort_id)
    if pid and attacker_cid != siege["attacker_cid"]:
        _merge(conn, pid, attacker_cid=attacker_cid, attacker_tid=payer_tid)
    return pid


def _stamp_gate(conn, war_id: str, opener: str, plot_id: str, day: int) -> bool:
    """Write sg['gate_opened'] on the WarNode - the one fact the war engine reads."""
    from db import war_engine as we
    row = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail", {"id": war_id})
    if not row:
        return False
    det = we._det(row[0])
    sg = det.get("siege") or {}
    if not sg.get("invest_day") or sg.get("fallen_day"):
        return False
    sg["gate_opened"] = {"by": opener, "plot_id": plot_id, "day": int(day)}
    det["siege"] = sg
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": war_id, "d": json.dumps(det)})
    return True


def strike_open_gate(conn, plot_id: str, now_min: int, *, events_out: list | None = None) -> dict:
    """The contest at the postern: strength against the defender's guard (keyed on the plot and the day). Only while the
    siege on that fort still stands (else the plot is abandoned). Failure: caught at the gate - the plot is found out,
    the defender learns it, and off-screen the court's exposure door seizes the traitor. Success: a public-in-effect
    opened_gate deed (the opener the doer, the leader a partner, the defender the victim, the besieging ruler the
    beneficiary), the besieger's bribe paid through purse.transfer, sg['gate_opened'] stamped. The war engine and
    war_leaguer take it from there: nothing here drops the fort."""
    plot = plots.get_plot(conn, plot_id)
    base = {"ok": False, "plot_id": str(plot_id or ""), "kind": KIND}
    if not plot or plot.get("kind") != KIND or plot.get("aim") != "open_gate":
        return {**base, "reason": "no_plot"}
    if plot["state"] == "brewing" and int(now_min) >= int(plot.get("ripe_min") or 0):
        plots.step_plot(conn, plot_id, int(now_min))
        plot = plots.get_plot(conn, plot_id)
    if plot["state"] != "ripe":
        return {**base, "reason": "not_ripe", "deferred": True}
    d = _detail(plot)
    if d.get("outcome"):
        return {**base, "reason": "already_struck", "deferred": True}
    minute, day = int(now_min), int(now_min) // 1440
    leader, lord = str(plot["leader_id"]), str(plot["target_id"])
    fort = str(plot.get("court_id") or "")
    siege = active_siege_on_fort(conn, fort)
    if not siege or siege["war_id"] != str(d.get("war_id") or siege["war_id"]):
        plots.set_state(conn, plot_id, "abandoned", now_min=minute)
        return {**base, "reason": "siege_ended", "state": "abandoned"}
    strength, guard = recompute_strength(conn, plot_id, day)
    members = plots.members_of(conn, plot_id)
    gate_hands = [m["cid"] for m in members if m["cid"] != leader and m["role"] in ("recruit", "supporter")
                  and pd._alive(conn, m["cid"])]
    opener = leader
    p = _success_p(strength, guard)
    if h01(f"gate_open|{plot_id}|{day}") >= p:
        return _gate_caught(conn, plot, day, events_out)
    from db import deeds
    attacker_cid = str(d.get("attacker_cid") or siege["attacker_cid"])
    deeds.record(conn, "opened_gate", opener, partner_ids=[c for c in gate_hands[:2]], victim_id=lord,
                 beneficiary_ids=[attacker_cid] if attacker_cid else [], fort_id=fort, minute=minute, ref_id=plot_id,
                 deed_id=f"deed_opened_gate_{plot_id}", teach_doers=True)
    bribe = int(d.get("bribe_d") or 0)
    paid = int(d.get("bribe_paid_d") or 0) if d.get("bribe_prepaid") else 0
    if bribe > 0 and not d.get("bribe_prepaid"):
        from db import purse
        paid = int(purse.transfer(conn, _purse_src(conn, str(d.get("attacker_tid") or siege["attacker_tid"]), attacker_cid),
                                  ("char", opener), bribe, "postern unbarred", partial=True,
                                  key=f"gate_bribe|{plot_id}", day_ord=day) or 0)
    if not _stamp_gate(conn, siege["war_id"], opener, plot_id, day):
        plots.set_state(conn, plot_id, "abandoned", now_min=minute)
        return {**base, "reason": "siege_ended", "state": "abandoned"}
    _merge(conn, plot_id, outcome="gate_opened", struck_min=minute, bribe_paid_d=paid, opener_cid=opener)
    plots.set_state(conn, plot_id, "succeeded", now_min=minute)
    return {**base, "ok": True, "outcome": "gate_opened", "state": "succeeded", "war_id": siege["war_id"],
            "opener_cid": opener, "bribe_paid_d": paid}


def _gate_caught(conn, plot: dict, day: int, events_out=None) -> dict:
    """Caught at the postern: the plot is found out and the defender learns its deeds (an NPC; the player only by
    word, never a rule). Off-screen the court's exposure door decides who is seized."""
    pid, minute = plot["id"], day * 1440 + 21 * 60
    _merge(conn, pid, outcome="gate_caught", struck_min=minute)
    plots.set_state(conn, pid, "exposed", now_min=minute)
    base = {"ok": True, "outcome": "gate_caught", "state": "exposed", "plot_id": pid, "exposed": True}
    lord = str(plot["target_id"])
    try:
        from db import deeds
        did = f"deed_plot_begun_{pid}"
        if lord and not pd._is_player(conn, lord) and deeds.get(conn, did) is not None:
            deeds.learn(conn, lord, did, "told", minute, queue=False)
        if not _detail(plot).get("c2_plot"):
            from db import court_plot_outcomes, plot_schemes
            fresh = plots.get_plot(conn, pid) or plot
            court_plot_outcomes.resolve_exposure(conn, fresh, plots.members_of(conn, pid),
                                                 plot_schemes._court_ctx(conn, fresh, day), day, after_strike=True)
    except Exception as exc:
        print(f"[plot_betray] exposure skipped: {exc}")
    return base


# ---------------------------------------------------------------------------------------------- the in-keep brain's doors
def betray_offers_for(conn, fort_id: str, cid: str, ctx=None, now_min: int = 0) -> dict:
    """What a soul in the player's keep may be offered as a betrayal this moment (idle_engine gates the lines):
      sell_secret_letter  grievance or greed (regard of his lord at -25 or worse, or Greedy), something to sell (a secret
                          he knows, or figures from his seat), and a rival of his lord's to sell it to;
      open_siege_gate     a siege stands before this fort and he has the hand and the motive (can_open_gate).
    -> {'choices': [intent], 'targets': {intent: [{cid, name, is_player, victim_cid}]}}."""
    out = {"choices": [], "targets": {}}
    lord = _lord_of(conn, fort_id)
    player = _player_id(conn)
    if not lord or lord == cid or cid == player or not pd._alive(conn, cid):
        return out
    day = int(now_min) // 1440 if now_min else 0
    if _opinion(conn, cid, lord) <= -25 or "Greedy" in pd._traits(conn, cid):
        if sellable_secrets(conn, cid, lord) or has_intel_access(conn, cid, lord):
            buyers = rival_buyers_of(conn, lord, exclude={cid})
            if buyers:
                out["choices"].append("sell_secret_letter")
                out["targets"]["sell_secret_letter"] = [
                    {"cid": b, "name": "", "is_player": b == player, "victim_cid": lord} for b in buyers[:3]]
    if can_open_gate(conn, cid, fort_id, day):
        out["choices"].append("open_siege_gate")
        out["targets"]["open_siege_gate"] = [{"cid": lord, "name": "", "is_player": lord == player, "victim_cid": lord}]
    return out


def act_in_keep(conn, fort_id: str, cid: str, intent: str, target_cid: str, now_min: int, *, body: str = "",
                place_id: str = "") -> dict:
    """The soul chose a betrayal (the model's decision). sell_secret_letter: target_cid is the BUYER; the plot is made
    and the letter sealed at once with the soul's own words (`body`, never a canned one) - the gathering the ripe days
    stand for is the brooding that led here. open_siege_gate: the gate plot begins (ripening 3 days, struck through the
    keep's strike door). -> {ok, outcome, reason}."""
    lord = _lord_of(conn, fort_id)
    now = int(now_min)
    if not lord or not cid or cid == lord:
        return {"ok": False, "reason": "no_lord"}
    if intent == "sell_secret_letter":
        if not str(body or "").strip():
            return {"ok": False, "reason": "no_letter_written"}
        if target_cid not in rival_buyers_of(conn, lord, exclude={cid}):
            return {"ok": False, "reason": "no_such_buyer"}
        pid = begin_betray(conn, cid, lord, aim="sell_secrets", buyer_cid=target_cid, now_min=now, in_keep=True,
                           place_id=place_id)
        if not pid:
            return {"ok": False, "reason": "nothing_to_sell_or_busy"}
        plots.set_state(conn, pid, "ripe", now_min=now)
        res = dispatch_secret_letter(conn, pid, now, body=body)
        if not res.get("ok"):
            plots.set_state(conn, pid, "abandoned", now_min=now)
            return {"ok": False, "reason": res.get("reason", "not_sent")}
        return {"ok": True, "outcome": "sold", "plot_id": pid, "letter_id": res.get("letter_id")}
    if intent == "open_siege_gate":
        if not can_open_gate(conn, cid, fort_id, now // 1440):
            return {"ok": False, "reason": "no_gate_to_open"}
        pid = begin_betray(conn, cid, lord, aim="open_gate", now_min=now, in_keep=True, place_id=place_id or fort_id)
        if not pid:
            return {"ok": False, "reason": "busy"}
        return {"ok": True, "outcome": "begun", "plot_id": pid}
    return {"ok": False, "reason": "bad_intent"}


# ---------------------------------------------------------------------------------------------- the off-screen pass
def _betray_rows(conn, states=ACTIVE) -> list[dict]:
    if not plots._has_plot_schema(conn):
        return []
    try:
        rows = _rows(conn, f"MATCH (p:PlotNode) WHERE p.kind = 'betray' AND p.state IN $s RETURN {plots._PLOT_COLS} "
                           "ORDER BY p.id ASC", {"s": list(states)})
    except Exception:
        return []
    return [plots._row_to_plot(r) for r in rows]


def daily_pass(conn, day_ord: int, events_out: list | None = None) -> dict:
    """The off-screen court pass for betray plots (call daily; genesis only when day_ord % 7 == 0; idempotent per day
    through last_step_min). (1) GENESIS, weekly, keyed: a bitter councillor who knows something of his lord and has a
    rival of the lord's to sell it to begins a sell_secrets plot; a gate-hand inside a besieged NPC fort with a motive
    begins an open_gate plot. (2) every off-screen betray plot ripens and strikes through strike_betray; a gate plot
    whose siege has ended is abandoned. Never in the player's own keep (those souls choose by the model, C2), never
    against the player by rule, never started by the player. -> {'started', 'struck', 'abandoned'}."""
    stats = {"started": 0, "struck": 0, "abandoned": 0}
    try:
        from db import court_plots
        player, excluded = court_plots.excluded_forts(conn)
    except Exception:
        player, excluded = "", set()
    now = int(day_ord) * 1440 + 12 * 60
    week = int(day_ord) // 7
    from db import plot_schemes
    if int(day_ord) % 7 == 0:
        led = {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:IN_PLOT]->(p:PlotNode) WHERE p.state IN ['brewing', 'ripe'] "
                                               "RETURN c.id ORDER BY c.id")}
        # -- sell_secrets genesis: councillors with a grudge, one batched read
        for a, lord, sc in _rows(
                conn, "MATCH (a:Character)-[o:OPINION_OF]->(l:Character) WHERE o.score <= $s AND a.council_of = l.id "
                      "AND coalesce(a.is_dead, false) = false AND NOT 'Player' IN a.roles "
                      "RETURN a.id, l.id, o.score ORDER BY a.id, l.id LIMIT 300", {"s": SELLER_OPINION}):
            a, lord = str(a), str(lord)
            if a in led or lord == player or a == player or h01(f"betray_gen|{a}|{week}") >= SELLER_GEN_P:
                continue
            home = plot_schemes.court_of_soul(conn, a)
            if home in excluded or plot_schemes.court_of_soul(conn, lord) in excluded or not pd._adult(conn, a, day_ord):
                continue
            buyers = rival_buyers_of(conn, lord, exclude={a})
            if not buyers:
                continue
            buyer = buyers[int(h01(f"betray_buyer|{a}|{week}") * len(buyers)) % len(buyers)]
            if begin_betray(conn, a, lord, aim="sell_secrets", buyer_cid=buyer, now_min=now):
                stats["started"] += 1
                led.add(a)
        # -- open_gate genesis: every siege on an NPC fort, once per week
        from db import war_engine as we, household_roles
        for w in we.active_wars(conn):
            if w.get("status") != "raging":
                continue
            sg = we._det(w.get("detail")).get("siege") or {}
            if not sg.get("invest_day") or sg.get("fallen_day") or sg.get("player"):
                continue
            fort = str(sg.get("target_loc") or we._county_fort(conn, str(sg.get("target_title") or w["goal_title"])) or "")
            if not fort or fort in excluded:
                continue
            for cid in sorted(household_roles._fort_resident_ids(conn, fort)):
                if cid in led or cid == player or h01(f"gate_gen|{w['id']}|{cid}|{week}") >= GATE_GEN_P:
                    continue
                m = can_open_gate(conn, cid, fort, day_ord)
                if m and begin_betray(conn, cid, m["lord"], aim="open_gate", war_id=m["war_id"], now_min=now):
                    stats["started"] += 1
                    led.add(cid)
                    break
    # -- ripen and strike (off-screen plots only)
    for p in _betray_rows(conn, ACTIVE):
        d = _detail(p)
        if d.get("c2_plot") or p["court_id"] in excluded or p["target_id"] == player:
            continue
        if int(p.get("last_step_min") or 0) // 1440 >= int(day_ord) and p["state"] == "ripe":
            continue
        if p["aim"] == "open_gate" and not active_siege_on_fort(conn, p["court_id"]):
            plots.set_state(conn, p["id"], "abandoned", now_min=now)
            stats["abandoned"] += 1
            continue
        plots.step_plot(conn, p["id"], now)
        p = plots.get_plot(conn, p["id"])
        if p["state"] != "ripe":
            continue
        res = strike_betray(conn, p["id"], now, events_out=events_out)
        if res.get("ok"):
            stats["struck"] += 1
        elif res.get("state") == "abandoned":
            stats["abandoned"] += 1
    return stats


weekly_pass = daily_pass
