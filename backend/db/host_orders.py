"""
host_orders — orders to a war host, by courier or by word of mouth (Realm
Statecraft wave 1, phase 1.4; plans/realm-statecraft.md 1.4, Review findings
3 and 4).

THE ORDER lives on the host: HostNode.detail

    "order":      {id, kind, target_loc, target_title, stance, issued_day,
                   effective_day, by}          the order in force
    "order_next": the same shape, effective_day in the future — the one order
                  still riding to the host (a newer one replaces it)

kind: advance (attacker; target_loc any enemy fort, '' = the goal's) | hold |
withdraw (to its own seat) | relieve (defender; to the besieged fort).
stance: seek | avoid. by: default | player | ai.

THE LEDGER READS ONLY THE WRITTEN DATE. `effective_order(host, day)` is pure:
the riding order once its effective_day has come, else the order in force,
else the default (attacker: advance on the goal, seek; defender: hold, seek).
So the instrument's arrival (which also writes the order in, idempotently)
and the war's daily pass agree whichever runs first, and N daily ticks equal
one N-day jump.

PRESENCE IS READ HERE, BY THE HTTP LAYER, NEVER BY THE LEDGER (war_field's
doctrine). The lord's county is `rider_fog.viewer_county` (journey-aware: on
the road he is where his party is, not where he set out); the host's county
is its live map position while it marches, else the county it stands in. The
same county: the word is law today. Elsewhere: the order rides as the
diplomacy instrument `host_order` for `courier_days` from the lord to the host
(the `host` locator), and effective_day = the rider's arrival day.

TAKE COMMAND: before the host's muster the lord writes a FACT on the war,
detail.command_claim = {cid, day, side}; _complete_muster reads it.

THE AI (wave 1): an AI defender facing a leaguer on a Tier-A war chooses each
campaign week between relieving and holding, by boldness (temperament) and
the perceived ratio of strength, with keyed dice. Tier-B wars are
positionless and get no orders.
THE AI (wave 3, Argon F13): ai_week splits by side - an AI attacker beaten
two to one in the field, or broke, withdraws (rational rulers only); a
cautious AI defender who will not relieve takes stance avoid. Only the
player's own host is skipped.
"""
import json
import zlib

from db import diplomacy as dp
from db import war_engine as we

KINDS = ("advance", "hold", "withdraw", "relieve")
STANCES = ("seek", "avoid")
AI_RELIEF_JITTER = 0.5      # keyed spread around the bold/strong threshold
AI_RATIO_CAP = 3.0          # a crushing count weighs no more than three to one


# ------------------------------------------------------------------- reading

def _det(host):
    return we._det((host or {}).get("detail"))


def default_order(side):
    if side == "attacker":
        return {"id": "", "kind": "advance", "target_loc": "",
                "target_title": "", "stance": "seek", "issued_day": 0,
                "effective_day": 0, "by": "default"}
    return {"id": "", "kind": "hold", "target_loc": "", "target_title": "",
            "stance": "seek", "issued_day": 0, "effective_day": 0,
            "by": "default"}


def effective_order(host, day_ord):
    """The order a host obeys on day_ord — pure on its recorded detail."""
    if not host:
        return default_order("attacker")
    det = _det(host)
    nxt = det.get("order_next") or None
    if nxt and int(nxt.get("effective_day") or 0) <= int(day_ord):
        return nxt
    cur = det.get("order") or None
    if cur and int(cur.get("effective_day") or 0) <= int(day_ord):
        return cur
    return default_order(host.get("side") or "attacker")


def riding_order(host, day_ord):
    nxt = _det(host).get("order_next") or None
    if nxt and int(nxt.get("effective_day") or 0) > int(day_ord):
        return nxt
    return None


def _host_by_id(conn, host_id):
    row = we._one(conn, "MATCH (h:HostNode {id: $id}) RETURN h.war_id, h.side",
                  {"id": host_id})
    if not row:
        return None
    return we._hosts_of(conn, row[0]).get(row[1])


def _live_war(conn, war_id):
    return next((w for w in we.active_wars(conn) if w["id"] == war_id), None)


def _write_detail(conn, host_id, det):
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.detail = $d",
                 {"id": host_id, "d": json.dumps(det)})


def _put_order(conn, host, order, day_ord):
    """The order in force (today or earlier) or the one riding order."""
    det = _det(host)
    if int(order.get("effective_day") or 0) <= int(day_ord):
        det["order"] = order
        det.pop("order_next", None)
    else:
        det["order_next"] = order
    _write_detail(conn, host["id"], det)


def promote(conn, host, day_ord):
    """Write a riding order into force once its day has come (idempotent;
    effective_order already reads it so — this only tidies the record)."""
    det = _det(host)
    nxt = det.get("order_next") or None
    if nxt and int(nxt.get("effective_day") or 0) <= int(day_ord):
        det["order"] = nxt
        det.pop("order_next", None)
        _write_detail(conn, host["id"], det)
        return True
    return False


# ------------------------------------------------------------------- places

def _positioned_rows():
    try:
        import tick_engine
        return tick_engine._positioned_journeys()
    except Exception:
        return []


def lord_county(conn, pid, rows=None):
    """The county under the lord's feet: on the road, his party's (journey-
    aware — war_field._player_county lags there); else his place's."""
    from db import rider_fog
    if rows is None:
        rows = _positioned_rows()
    return rider_fog.viewer_county(conn, pid, rows)


def host_county_live(conn, host, rows=None, day_ord=None):
    """Where the host is, for the HTTP layer: its live map position while it
    marches (else its route plan), the county it stands in otherwise."""
    if not host:
        return None
    if host.get("state") == "marching":
        from db import rider_fog
        if rows is None:
            rows = _positioned_rows()
        jid = f"war_host_{host['id']}"
        for r in rows or []:
            if r.get("character_id") == jid:
                return rider_fog.county_at(conn, r.get("x"), r.get("y"))
        return we.host_county_on(conn, host, int(day_ord or dp._today(conn)))
    return we._county_of(conn, we._host_place(conn, host))


def host_locator(conn, host_id):
    """diplomacy 'host' locator: the place a courier rides for — where the
    host stands, or on the march the fort of the county its route has
    reached (else the place it marches to)."""
    host = _host_by_id(conn, host_id)
    if not host:
        return None
    if host.get("state") == "marching":
        county = we._plan_county(_det(host), dp._today(conn))
        if county:
            return we._fort_in_county(conn, county)
        return host.get("target_loc") or we._host_place(conn, host)
    return we._host_place(conn, host)


dp.register_locator("host", host_locator)


# ---------------------------------------------------------------- validation

def _today(conn):
    return dp._today(conn)


def _title_name(conn, tid):
    row = we._one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": tid})
    return we._strip(we._collapse_name(row[0])) if row and row[0] else tid


def _loc_name(conn, loc):
    row = we._one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name",
                  {"l": loc})
    return we._strip(row[0]) if row and row[0] else "the walls"


def valid_targets(conn, war):
    """Every enemy fortification an attacker may advance on: the fort of each
    county of the defender's realm (the goal's always, first), less the
    forts this war has already taken."""
    ctx = we.WarContext(conn, _today(conn))
    taken = set(we._det(war["detail"]).get("taken") or [])
    goal = war["goal_title"]
    tids = [t for t in ctx.members(war["defender_title"])
            if ctx._title.get(t, ("",))[0] == "Count"]
    if goal not in tids:
        tids.append(goal)
    out = []
    for t in sorted(set(tids)):
        if t in taken:
            continue
        fort = we._county_fort(conn, t)
        if not fort:
            continue
        row = {"loc_id": fort, "title_id": t,
               "name": we._strip(ctx.title_name(t)), "goal": t == goal}
        row.update(approach_options(conn, war, fort, t))
        out.append(row)
    out.sort(key=lambda x: (not x["goal"], x["name"], x["loc_id"]))
    return out


APPROACHES = ("town", "outer_gate")


def approach_options(conn, war, fort, title):
    """P11b (R12, section 4): the ways in at `fort` - ["town", "outer_gate"] at a JOINED castle above a walled
    town not yet taken whose own curtain stands (siege_stage_plan decides it, the one rule the investing reads),
    else [] (one way only). With the choice: the town's name and its wall level (2 = stone)."""
    try:
        stg = we.siege_stage_plan(conn, we._det(war.get("detail")), fort, want="outer_gate", title=title)
    except Exception as exc:
        print(f"[orders] approach read skipped: {exc}")
        return {"approaches": []}
    if stg.get("approach") != "outer_gate":
        return {"approaches": []}
    plain = we.siege_stage_plan(conn, we._det(war.get("detail")), fort, title=title)
    return {"approaches": list(APPROACHES), "town_name": we._strip(stg.get("town_name") or ""),
            "town_wall_level": int(plain.get("town_wall_level") or 0)}


def _siege_standing(war):
    sg = we._det(war["detail"]).get("siege") or {}
    return bool(sg.get("invest_day")) and not sg.get("fallen_day")


def allowed_kinds(war, side):
    out = ["hold", "withdraw"]
    if side == "attacker":
        out.insert(0, "advance")
    elif _siege_standing(war):
        out.insert(0, "relieve")
    return out


def build_order(conn, war, host, kind, target_loc=None, stance=None,
                day_ord=0, by="player", approach=None):
    """(order, error) — validated against the war and the host's side.
    `approach` (advance only, P11b): "town" (the default) or "outer_gate",
    the latter only where the fort offers it (approach_options)."""
    side = host["side"]
    if kind not in KINDS:
        return None, "no such order"
    cur = effective_order(host, day_ord)
    stance = stance or cur.get("stance") or "seek"
    kept = False
    if kind == "advance" and not target_loc and cur.get("kind") == "advance":
        target_loc = cur.get("target_loc") or None   # a stance change keeps the fort
        if not approach and cur.get("approach") == "outer_gate":
            approach, kept = "outer_gate", True   # ... and the way in, while it is still there
    if stance not in STANCES:
        return None, "no such stance"
    tl, tt = "", ""
    if kind == "advance":
        if side != "attacker":
            return None, "a defending host does not march on the enemy's forts"
        if target_loc:
            hit = next((t for t in valid_targets(conn, war)
                        if t["loc_id"] == target_loc), None)
            if not hit:
                return None, "that is no enemy fort this war can reach"
            tl, tt = hit["loc_id"], hit["title_id"]
        if approach and approach not in APPROACHES:
            return None, "no such approach"
        if approach == "outer_gate":
            hit = next((t for t in valid_targets(conn, war)
                        if ((t["loc_id"] == tl) if tl else t["goal"])), None)
            if not hit or "outer_gate" not in (hit.get("approaches") or ()):
                if not kept:
                    return None, "there is no outer gate to go at there"
                approach = "town"
    elif kind == "relieve":
        if side != "defender":
            return None, "only the defender relieves a leaguer"
        if not _siege_standing(war):
            return None, "no leaguer stands to be lifted"
    return {"id": "", "kind": kind, "target_loc": tl, "target_title": tt,
            "stance": stance, "issued_day": int(day_ord),
            "effective_day": int(day_ord), "by": by,
            "approach": (approach or "town") if kind == "advance" else ""}, ""


# ---------------------------------------------------------------- sentences

def order_sentence(conn, war, host, order):
    det_w = we._det(war["detail"])
    goal = we._strip(det_w.get("goal_name", "the prize"))
    kind = order.get("kind")
    state = host.get("state")
    if kind == "advance":
        where = (_title_name(conn, order["target_title"])
                 if order.get("target_title")
                 and order["target_title"] != war["goal_title"] else goal)
        if state == "marching":
            s = f"Your host is marching on {where}"
        elif state == "besieging":
            s = f"Your host sits before {where}"
        else:
            s = f"Your host is ordered to advance on {where}"
    elif kind == "hold":
        s = ("Your host halts where it stands" if state == "marching"
             else "Your host holds where it stands")
    elif kind == "withdraw":
        s = ("Your host is marching home" if state == "marching"
             else "Your host is withdrawn and camps at home")
    else:
        s = ("Your host is marching to lift the leaguer" if state == "marching"
             else "Your host is ordered to lift the leaguer")
    if order.get("stance") == "avoid":
        s += ", and will not offer battle"
    return s + "."


KIND_LABELS = {"advance": "Advance", "hold": "Hold where you stand",
               "withdraw": "Withdraw home", "relieve": "Lift the leaguer"}


def short_sentence(conn, war, order):
    k = order.get("kind")
    if k == "advance":
        tgt = order.get("target_title")
        name = (_title_name(conn, tgt) if tgt and tgt != war["goal_title"]
                else we._strip(we._det(war["detail"]).get("goal_name", "the prize")))
        s = f"advance on {name}"
    elif k == "hold":
        s = "hold where it stands"
    elif k == "withdraw":
        s = "withdraw home"
    else:
        s = "march to lift the leaguer"
    if order.get("stance") == "avoid":
        s += ", offering no battle"
    return s


# ------------------------------------------------------------ the instrument

def _narrate(conn, inst):
    p = inst.get("payload") or {}
    war = _war_any(conn, p.get("war_id", ""))
    o = p.get("order") or {}
    if not war:
        return "Orders under seal to a host in the field."
    return (f"Orders under seal to the host of "
            f"{we._strip(we._det(war['detail']).get('atk_name' if p.get('side') == 'attacker' else 'def_name', ''))}: "
            f"{short_sentence(conn, war, o)}.")


def _war_any(conn, war_id):
    try:
        from db import peace_terms
        return peace_terms._war_any(conn, war_id)
    except Exception:
        return None


def _arrive(conn, inst, day):
    """The rider reaches the host: the order is written into force (it was
    already in force by its date - this tidies the record). A host gone, a
    war ended, or an order since countermanded makes the instrument void."""
    p = inst.get("payload") or {}
    host = _host_by_id(conn, p.get("host_id", ""))
    war = _live_war(conn, p.get("war_id", ""))
    if not host or not war or war["status"] != "raging" \
            or host["state"] == "disbanded":
        inst["state"] = "void"
        return []
    det = _det(host)
    oid = (p.get("order") or {}).get("id")
    mine = [o for o in (det.get("order_next"), det.get("order"))
            if o and o.get("id") == oid]
    if not mine:
        inst["state"] = "void"     # countermanded by a later word
        return []
    promote(conn, host, day)
    return []


dp.register_kind("host_order", arrive=_arrive, narrate=_narrate)


# ---------------------------------------------------------------- the player

def _player_host(conn, war_id):
    """(war, side, host, error)."""
    war = _live_war(conn, war_id)
    if not war or war["status"] != "raging":
        return None, None, None, {"ok": False, "reason": "no such war still rages"}
    side = we._player_belligerent(conn, war)
    if not side:
        return war, None, None, {"ok": False,
                                 "reason": "that host is not yours to command"}
    host = we._hosts_of(conn, war_id).get(side)
    if not host or host["state"] == "disbanded":
        return war, side, None, {"ok": False,
                                 "reason": "your banners have not yet mustered"}
    return war, side, host, None


def _order_id(host_id, day_ord, det):
    seq = int(det.get("order_seq") or 0) + 1
    return f"ord_{zlib.crc32(f'{host_id}|{day_ord}|{seq}'.encode()) & 0xFFFFFFFF:08x}", seq


def issue(conn, war_id, kind, target_loc=None, stance=None, rows=None,
          force_immediate=False, approach=None):
    """The lord's order. At the host's side (same county) it is law today;
    else it rides as an instrument and takes effect the day the rider
    arrives. `rows` are positioned journey rows (tick_engine), passed by a
    probe; `force_immediate` is the war field's verb (he stands there)."""
    war, side, host, err = _player_host(conn, war_id)
    if err:
        return err
    today = _today(conn)
    pid = dp.player_id(conn)
    order, bad = build_order(conn, war, host, kind, target_loc, stance, today,
                             approach=approach)
    if bad:
        return {"ok": False, "reason": bad}
    det = _det(host)
    oid, seq = _order_id(host["id"], today, det)
    order["id"] = oid
    if rows is None:
        rows = _positioned_rows()
    lc = lord_county(conn, pid, rows)
    hc = host_county_live(conn, host, rows, today)
    at_side = force_immediate or bool(lc and hc and lc == hc)
    phrase = short_sentence(conn, war, order)
    if at_side:
        order["effective_day"] = today
        det = _det(host)
        det["order_seq"] = seq
        det["order"] = order
        det.pop("order_next", None)
        _write_detail(conn, host["id"], det)
        return {"ok": True, "immediate": True, "effective_day": today,
                "order": order,
                "lines": [f"At your side, your word is law: the host will "
                          f"{phrase}."]}
    to_cid = host.get("commander_cid") or ""
    if to_cid == pid:
        to_cid = ""
    sent = dp.send(conn, "host_order", pid, to_cid,
                   {"war_id": war_id, "host_id": host["id"], "side": side,
                    "order": dict(order)},
                   today, from_title=host["owner_title"],
                   to_kind="host", to_ident=host["id"])
    order["effective_day"] = int(sent["arrive_day"])
    det = _det(host)
    det["order_seq"] = seq
    if order["effective_day"] <= today:
        det["order"] = order
        det.pop("order_next", None)
    else:
        det["order_next"] = order
    _write_detail(conn, host["id"], det)
    dp.after_commit(conn, sent.get("letters") or [])
    n = order["effective_day"] - today
    return {"ok": True, "immediate": False, "effective_day": order["effective_day"],
            "inst_id": sent["id"], "order": order,
            "lines": [f"The orders are sealed and a rider takes the road; the "
                      f"host should have them in {n} day{'s' if n != 1 else ''}"
                      f" — to {phrase}."]}


def take_command(conn, war_id):
    """Before the muster: a recorded claim that the lord leads his own host."""
    war = _live_war(conn, war_id)
    if not war:
        return {"ok": False, "reason": "no such war stands"}
    side = we._player_belligerent(conn, war)
    if not side:
        return {"ok": False, "reason": "that host is not yours to command"}
    if we._hosts_of(conn, war_id).get(side):
        return {"ok": False,
                "reason": "the host has mustered; its commander is named"}
    pid = dp.player_id(conn)
    det = we._det(war["detail"])
    claim = det.get("command_claim") or {}
    if claim.get("cid") == pid and claim.get("side") == side:
        return {"ok": True, "lines": ["You have already said you will lead them."]}
    det["command_claim"] = {"cid": pid, "day": _today(conn), "side": side}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war_id, "d": json.dumps(det)})
    return {"ok": True,
            "lines": ["Word goes to the muster: when the banners gather, you "
                      "will lead them yourself."]}


def card(conn, war, side, rows=None):
    """The Military book's host block for one of the lord's wars: sentences
    and the chips' data, never a number of men."""
    today = _today(conn)
    pid = dp.player_id(conn)
    host = we._hosts_of(conn, war["id"]).get(side)
    det_w = we._det(war["detail"])
    claim = det_w.get("command_claim") or {}
    claimed = claim.get("cid") == pid and claim.get("side") == side
    if not host or host["state"] == "disbanded":
        return {"mustered": False, "command_claimed": claimed,
                "can_take_command": (war["status"] in ("herald", "raging")
                                     and not claimed and not host),
                "line": ("You will lead the host yourself when it musters."
                         if claimed else "Your banners are still gathering."),
                "kinds": [], "targets": []}
    order = effective_order(host, today)
    riding = riding_order(host, today)
    if rows is None:
        rows = _positioned_rows()
    lc = lord_county(conn, pid, rows)
    hc = host_county_live(conn, host, rows, today)
    at_side = bool(lc and hc and lc == hc)
    adv = riding if (riding and riding.get("kind") == "advance") else order
    out = {"mustered": True, "host_id": host["id"], "side": side,
           "line": order_sentence(conn, war, host, order),
           "kind": order.get("kind"), "stance": order.get("stance"),
           "target_loc": adv.get("target_loc") or "",
           "at_side": at_side,
           "at_side_line": ("You are at your host's side; your word is law."
                            if at_side else ""),
           "riding_line": "", "kinds": allowed_kinds(war, side),
           "targets": [], "command_claimed": claimed,
           "can_take_command": False,
           "commander": we._strip(we._det(host.get("detail"))
                                  .get("commander_name") or "")}
    if riding:
        n = int(riding["effective_day"]) - today
        out["riding_line"] = (f"A rider carries new orders — to "
                              f"{short_sentence(conn, war, riding)}; he "
                              f"reaches the host in {n} day"
                              f"{'s' if n != 1 else ''}.")
    if side == "attacker":
        try:
            targets = [{"loc_id": t["loc_id"], "name": t["name"],
                        "goal": t["goal"],
                        "approaches": t.get("approaches") or [],
                        "town_name": t.get("town_name") or ""}
                       for t in valid_targets(conn, war)]
            out["targets"] = targets
            if not out["target_loc"] and adv.get("kind") == "advance":
                goal_t = next((t for t in targets if t["goal"]), None)
                if goal_t:
                    out["target_loc"] = goal_t["loc_id"]
            out["approach"] = adv.get("approach") or "town"
        except Exception as exc:
            print(f"[orders] targets skipped: {exc}")
    if not at_side:
        try:
            eta = dp.courier_days(conn, dp.where_is(conn, pid),
                                  host_locator(conn, host["id"]))
            out["eta_line"] = (f"A rider needs about {eta} day"
                               f"{'s' if eta != 1 else ''} to reach it.")
        except Exception:
            out["eta_line"] = ""
    return out


# -------------------------------------------------------------------- the AI

def _ruler_of(conn, top):
    from db import death_engine as de
    row = we._one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                        f"WHERE {de.alive('c')} RETURN c.id ORDER BY c.id LIMIT 1",
                  {"t": top})
    if not row:
        return None
    # a child lord's host is ordered by his REGENT's temper (regency_rule): this reads the
    # boldness and rationality that decide the AI's orders, nothing else
    try:
        from db import regency_rule
        return regency_rule.decider_for(conn, row[0])
    except Exception as exc:
        print(f"[host_orders] regency read skipped: {exc}")
        return row[0]


def ai_relieves(conn, war, day_ord):
    """(relieve?, why) for the defender's ruler: boldness (-1..1) plus the
    perceived ratio's lean (ours over theirs, less one) against keyed dice."""
    ruler = _ruler_of(conn, war["defender_title"])
    try:
        from db import temperament
        bold = float(temperament.values_of(conn, ruler).get("boldness", 0)) / 100.0 \
            if ruler else 0.0
    except Exception:
        bold = 0.0
    try:
        ratio = we.perceived_ratio(conn, war["defender_title"],
                                   war["attacker_title"])
    except Exception:
        ratio = None
    lean = 0.0 if ratio is None else min(AI_RATIO_CAP, float(ratio)) - 1.0
    dice = (we.h01(f"relief|{war['id']}|{day_ord}") - 0.5) * AI_RELIEF_JITTER
    score = bold + lean + dice
    return score > 0, {"bold": round(bold, 3), "ratio": ratio,
                       "score": round(score, 3)}


AI_WITHDRAW_RATIO = 0.5    # wave 3: an attacker out-counted two to one in the field
AI_OUTER_GATE_RATIO = 4.0   # P11b: a host this many times the castle's own garrison may go at the outer gate
AI_OUTER_GATE_JITTER = 1.5  # keyed spread (per war and week) around that ratio
AI_OUTER_GATE_STONE = 2     # ... and only when the town's wall is stone: a ditch is the quicker way in
AI_CAUTIOUS_BOLDNESS = -25  # wave 3: a defender this cautious keeps behind his walls


def _ai_order(conn, host, kind, stance, day_ord):
    det = _det(host)
    det["order"] = {"id": f"ai_{day_ord}", "kind": kind, "target_loc": "",
                    "target_title": "", "stance": stance,
                    "issued_day": int(day_ord), "effective_day": int(day_ord),
                    "by": "ai"}
    det.pop("order_next", None)
    _write_detail(conn, host["id"], det)


def _values(conn, cid):
    if not cid:
        return {}
    try:
        from db import temperament
        return temperament.values_of(conn, cid) or {}
    except Exception:
        return {}


def ai_attacker_withdraws(conn, war, ha, hd):
    """(withdraw?, why) for the attacker's ruler (Realm Statecraft wave 3,
    plan 3.3 / Argon F13): a rational ruler (rationality > 0) turns for home
    when his host in the field is out-counted two to one (its banners against
    the defender's host - the count the war itself has thinned; the AI reads
    the true figures) or his chest can no longer pay the week's bread.
    No dice: the same war on the same day decides the same way."""
    ruler = _ruler_of(conn, war["attacker_title"])
    rat = float(_values(conn, ruler).get("rationality", 0))
    if rat <= 0:
        return False, {"rationality": rat}
    ratio = int(ha.get("banners") or 0) / max(1, int(hd.get("banners") or 0))
    # The leader's OWN share of the bread (allies pay theirs from their own
    # chests); _upkeep_quote over the whole allied host would call him broke
    # for men he does not feed.
    _charge, broke = we._side_upkeep(conn, war, ha, "attacker")
    go = ratio < AI_WITHDRAW_RATIO or bool(broke)
    return go, {"rationality": rat, "ratio": round(ratio, 3), "broke": bool(broke)}


def _ai_attacker(conn, war, ha, hd, day_ord):
    cur = effective_order(ha, day_ord)
    if cur.get("by") == "player" or cur.get("kind") == "withdraw":
        return False
    go, _why = ai_attacker_withdraws(conn, war, ha, hd)
    if not go:
        return _ai_approach(conn, war, ha, cur, day_ord)
    _ai_order(conn, ha, "withdraw", cur.get("stance") or "seek", day_ord)
    return True


def ai_approach(conn, war, ha, cur, day_ord):
    """("town" | "outer_gate", why) for an AI attacker advancing on a fort that offers both (P11b, section 4):
    the outer gate when the town's wall is stone (taking it would cost a second leaguer) and his host is
    strong enough against the castle's own garrison to storm the harder way; else the town. Keyed per war and
    week (h01), no state drawn; None when the fort offers one way only."""
    title = cur.get("target_title") or war["goal_title"]
    fort = cur.get("target_loc") or we._county_fort(conn, title) or ""
    opts = approach_options(conn, war, fort, title) if fort else {"approaches": []}
    if "outer_gate" not in opts["approaches"]:
        return None, {}
    if int(opts.get("town_wall_level") or 0) < AI_OUTER_GATE_STONE:
        return "town", {"wall": int(opts.get("town_wall_level") or 0)}
    g = int(we.siege_garrison_of(conn, title, target_loc=fort)["garrison"] or 0)
    ratio = int(ha.get("banners") or 0) / max(1, g)
    bar = AI_OUTER_GATE_RATIO + (we.h01(f"approach|{war['id']}|{int(day_ord) // 7}") - 0.5) * AI_OUTER_GATE_JITTER
    return ("outer_gate" if ratio >= bar else "town"), {"ratio": round(ratio, 3), "bar": round(bar, 3)}


def _ai_approach(conn, war, ha, cur, day_ord):
    """Write the AI's way in on its advance order while the host has not yet sat down (the investing reads it)."""
    if cur.get("kind") != "advance" or (we._det(war["detail"]).get("siege") or {}).get("invest_day"):
        return False
    way, _why = ai_approach(conn, war, ha, cur, day_ord)
    if not way or way == (cur.get("approach") or "town"):
        return False
    det = _det(ha)
    det["order"] = dict(cur, id=f"ai_{day_ord}", approach=way, issued_day=int(day_ord),
                        effective_day=int(day_ord), by="ai")
    det.pop("order_next", None)
    _write_detail(conn, ha["id"], det)
    return True


def _ai_defender(conn, war, ha, hd, day_ord):
    """A leaguer standing: relieve or not (ai_relieves, keyed). A CAUTIOUS
    defender who will not relieve (boldness <= AI_CAUTIOUS_BOLDNESS) takes
    stance avoid: he holds behind his walls and refuses the field, before a
    siege as during one (_siege_standing gates only the relief)."""
    cur = effective_order(hd, day_ord)
    if cur.get("by") == "player" or cur.get("kind") == "relieve":
        return False
    if _siege_standing(war):
        dest = we.order_dest(conn, war, hd, {"kind": "relieve"})
        if dest and dest != we._host_place(conn, hd):
            go, _why = ai_relieves(conn, war, day_ord)
            if go:
                _ai_order(conn, hd, "relieve", "seek", day_ord)
                return True
    if cur.get("stance") == "avoid":
        return False
    bold = float(_values(conn, _ruler_of(conn, war["defender_title"]))
                 .get("boldness", 0))
    if bold > AI_CAUTIOUS_BOLDNESS:
        return False
    _ai_order(conn, hd, "hold", "avoid", day_ord)
    return True


def ai_week(conn, war, ha, hd, day_ord):
    """Tier A, the AI's weekly orders to its hosts (keyed or deterministic),
    split by side (Argon F13): the attacker branch (withdraw when beaten in
    the field or broke, a rational ruler only) and the defender branch
    (relieve a standing leaguer by boldness and ratio; a cautious defender who
    will not relieve takes stance avoid). Each branch skips only the PLAYER'S
    own host - an AI host facing the lord still decides. Tier B wars are
    positionless and get no orders, as before. Returns True when it wrote."""
    if war.get("tier") != "A" or not ha or not hd:
        return False
    _pid, ptitles = we._player_and_titles(conn)
    mine = set(ptitles or [])
    try:
        from db import regency_rule
        if mine and regency_rule.rules(conn):
            mine = set()        # a child lord's hosts are the regent's to order, like an AI's
    except Exception as exc:
        print(f"[host_orders] regency read skipped: {exc}")
    wrote = False
    if ha["state"] != "disbanded" and ha["owner_title"] not in mine:
        if _ai_attacker(conn, war, ha, hd, day_ord):
            wrote = True
    if hd["state"] != "disbanded" and hd["owner_title"] not in mine:
        if _ai_defender(conn, war, ha, hd, day_ord):
            wrote = True
    return wrote
