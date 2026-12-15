"""
war_view.py - the war card's picture of a war (Realm Statecraft 1.9).

Pure reads, no writes. One call, `card(conn, war, side)`, gives the Military
book four blocks for one side of one war:

  tide     the one number allowed across the boundary: the side's own demand
           on the peace-terms scale (-100 we yield .. +100 they yield), drawn
           as a bar position - the same scale the terms composer prices in -
           with the white-peace band and the score sentence for a caption.
  clock    how old the war is, the stage of the hosts, the day the fatigue
           rule would end it in a white peace, and whose chest is empty.
  balance  two facing bar weights (0..1, summing to 1) from the marshal's
           perceived ratio, never a count of banners; None = cannot count.
  edge     the battle model's own inputs in words, for each side.

Every sentence is digit-free (the war-score law) except the fatigue line's
year. The edge mirrors war_engine._host_edge's TERMS without changing it: if
a term is added there, a phrase is added here.
"""
import datetime
import json

from db import war_engine as we

WHITE_BAND = 60          # |demand| under this at the fatigue day = white peace

_FEASTS = (               # (month, day, how the house names it)
    (1, 6, "Epiphany"), (2, 2, "Candlemas"), (3, 25, "Lady Day"),
    (4, 16, "Easter"), (6, 24, "Midsummer"), (8, 1, "Lammas"),
    (9, 29, "Michaelmas"), (11, 1, "All Hallows"),
    (11, 11, "the feast of St Martin"), (12, 25, "Christmas"),
)

_UNITS = ("zero", "one", "two", "three", "four", "five", "six", "seven",
          "eight", "nine", "ten", "eleven", "twelve")


def _words(n):
    n = int(n)
    if n < len(_UNITS):
        return _UNITS[n]
    return "many"


def _today(conn):
    row = we._one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def other(side):
    return "defender" if side == "attacker" else "attacker"


def _top(war, side):
    return war["attacker_title"] if side == "attacker" else war["defender_title"]


# ------------------------------------------------------------------ the clock

def age_sentence(days):
    days = max(0, int(days))
    if days < 7:
        return "The war is days old."
    if days < 60:
        w = days // 7
        return f"{_words(w).capitalize()} week{'s' if w != 1 else ''} in."
    months = days // 30
    if months < 24:
        return f"{_words(months).capitalize()} months in."
    years, m = divmod(months, 12)
    s = f"{_words(years).capitalize()} years"
    if m:
        s += f" and {_words(m)} month{'s' if m != 1 else ''}"
    return s + " in."


def feast_phrase(day_ord):
    """'the feast of St Martin, 1067' - the nearest marking day to the date,
    'about' when it is more than a few days off."""
    d = datetime.date.fromordinal(int(day_ord))
    best = None
    for yr in (d.year - 1, d.year, d.year + 1):
        for mo, dd, name in _FEASTS:
            f = datetime.date(yr, mo, dd)
            gap = abs((f - d).days)
            if best is None or gap < best[0]:
                best = (gap, f, name)
    gap, f, name = best
    pre = "" if gap <= 3 else "about "
    return f"{pre}{name}, {f.year}"


def _broke(conn, war, hosts, side):
    """Is this side's chest empty today (the same quote the weekly step
    uses)? No mustered host, no upkeep, no broke."""
    h = hosts.get(side)
    if not h or h.get("state") == "disbanded":
        return False
    try:
        # The LEADER's flag: with allies in the host the bread is split, but
        # "our chest is empty" speaks of the leader's own (Realm Statecraft 3.2).
        return bool(we._side_upkeep(conn, war, h, side)[1])
    except Exception:
        return False


def foe_figures_known(conn, war, side):
    """May the lord READ the other side's chest? Only at the REAL tier of
    knowledge for that side's realm (realm_knowledge; Argon F1): below it a
    foe's empty chest is never reported, because the report itself would be
    the figure."""
    try:
        from db import realm_knowledge as rk
        pid = rk.player_id(conn)
        if not pid:
            return True
        return rk.tier_of(conn, pid, _top(war, other(side))) >= rk.REAL
    except Exception as exc:
        print(f"[war_view] foe tier read skipped: {exc}")
        return False


def _stage(war, hosts, side):
    ha, hd = hosts.get("attacker"), hosts.get("defender")
    live = [h for h in (ha, hd) if h and h.get("state") != "disbanded"]
    if len(live) < 2:
        return "mustering", "The banners are still gathering."
    if ha.get("state") == "besieging":
        if side == "attacker":
            return "besieging", "Our host lies before the walls."
        return "besieging", "The enemy lies before our walls."
    if any(h.get("state") == "marching" for h in live):
        return "marching", "The hosts are on the march."
    return "camped", "The hosts are in camp."


def _clock(conn, war, side, today, hosts):
    age = max(0, today - int(war["started_day"]))
    # Their chest is ours to read only at the REAL tier. Below it the date is
    # worked from OUR chest alone and said as "at the latest": the war may
    # end sooner, and the card cannot tell the lord why.
    seen = foe_figures_known(conn, war, side)
    b_ours = _broke(conn, war, hosts, side)
    b_theirs = _broke(conn, war, hosts, other(side)) if seen else False
    broke = b_ours or b_theirs
    days = we.BROKE_FATIGUE_DAYS if broke else we.WAR_FATIGUE_DAYS
    fday = int(war["started_day"]) + days
    stage, stage_line = _stage(war, hosts, side)
    if fday > today:
        if seen:
            fline = (f"If neither side is clearly ahead by {feast_phrase(fday)}, "
                     f"the war ends in a white peace.")
        else:
            fline = (f"At the latest, if neither side is clearly ahead by "
                     f"{feast_phrase(fday)}, the war ends in a white peace.")
    else:
        fline = ("The war has run its course: unless one side takes a clear "
                 "lead, it ends in a white peace any week now.")
    if b_ours and b_theirs:
        broke_line = "Both chests are empty; the war cannot be paid for long."
    elif b_ours:
        broke_line = "Our chest is empty; the men go unpaid and the war wears out sooner."
    elif b_theirs:
        broke_line = "Their chest is empty; the war wears out sooner."
    else:
        broke_line = ""
    return {"age_days": age, "line": age_sentence(age), "stage": stage,
            "stage_line": stage_line, "fatigue_day": fday,
            "fatigue_line": fline,
            "broke": ("both" if b_ours and b_theirs else
                      "ours" if b_ours else "theirs" if b_theirs else ""),
            "broke_line": broke_line}


# ----------------------------------------------------------------- the edge

def _commander_phrase(conn, host, ours, me):
    cid = we._battle_commander(conn, host)
    if not cid:
        return ""
    m = we.martial_of(conn, cid)
    if ours and cid == me:
        who = "You command"
    else:
        row = we._one(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
                      {"c": cid})
        nm = we._strip(row[0]) if row and row[0] else "A knight"
        who = f"{nm} commands"
    if m >= 12:
        tail = "a seasoned soldier"
    elif m <= 6:
        tail = "an untried commander"
    else:
        tail = "a steady hand"
    return f"{who} — {tail}."


def _knights_phrase(host):
    try:
        kn = len(json.loads(host.get("knights") or "[]"))
    except Exception:
        kn = 0
    if kn <= 0:
        return ""
    if kn <= 2:
        return "A few knights ride with us."
    if kn <= 5:
        return "Several knights ride with us."
    return "A strong retinue of knights rides with us."


def _ours_host_phrases(conn, host, fm, state):
    """The host-borne terms of _host_edge, in words - our side only."""
    out = []
    hdet = we._det(host.get("detail"))
    tid = host.get("owner_title")
    try:
        con = host.get("contributions")
        con = json.loads(con) if isinstance(con, str) else (con or {})
    except Exception:
        con = {}
    dtid = list(con.keys())[0] if len(con) == 1 and not hdet.get("ally_keys") else tid
    drill = fm.drill_edge(state, dtid)
    quality = float(hdet.get("quality_pts") or 0.0)
    if drill >= 1.0:
        out.append("The levy is well drilled.")
    elif drill > 0:
        out.append("The levy has been drilled a little.")
    if quality >= 0.75:
        out.append("The host is well found, with seasoned men in the ranks.")
    kinds = []
    for c in fm._companies(state, tid):
        k = c.get("kind")
        if k in fm.COMPANY_KINDS and k not in kinds:
            kinds.append(k)
    if kinds and float(fm.company_edge(state, tid) or 0.0) > 0:
        lab = [fm.COMPANY_KINDS[k]["label"] for k in kinds]
        out.append("A company of " + " and ".join(lab) + " serves with the host.")
    try:
        if float(we._county_adders(conn, tid).get("levy_edge") or 0.0) > 0:
            out.append("The seat's war works sharpen the levy.")
    except Exception:
        pass
    kp = _knights_phrase(host)
    if kp:
        out.append(kp)
    if hdet.get("blessed"):
        out.append("The banners were blessed.")
    return out


def edge_view(conn, war, side, today, hosts):
    """{'ours': [...], 'theirs': [...]} - words for each active edge input.
    Ours in full; theirs only the commander, the ground and a broke chest
    (Realm Statecraft wave 2 widens theirs by the knowledge tier - add the
    terms HERE, behind the tier, never in ours)."""
    from db import finance_engine as fe, finance_military as fm
    me = None
    try:
        from db import diplomacy as dp
        me = dp.player_id(conn)
    except Exception:
        pass
    foe = other(side)
    state = fe._load_state(conn)
    ours, theirs = [], []

    hm, hf = hosts.get(side), hosts.get(foe)
    if hm and hm.get("state") != "disbanded":
        p = _commander_phrase(conn, hm, True, me)
        if p:
            ours.append(p)
        ours.extend(_ours_host_phrases(conn, hm, fm, state))
        if we._det(hm.get("detail")).get("ally_keys"):
            ours.append("The banners of our allies ride in the host.")
    if hf and hf.get("state") != "disbanded":
        p = _commander_phrase(conn, hf, False, me)
        if p:
            theirs.append(p)
        if we._det(hf.get("detail")).get("ally_keys"):
            theirs.append("Allies have sent banners to their host.")

    if side == "defender":
        ours.append("We hold our own ground.")
    else:
        theirs.append("They hold their own ground.")

    # The defender's relief, as resolve_battle reads it (a recorded fact).
    det = we._det(war.get("detail"))
    rel = (det.get("leaguer_prep") or {}).get("relief") or {}
    relief = (rel.get("day") is not None and not rel.get("taken")) \
        or we._relief_arrived(war, hosts.get("defender"), today)
    if relief and side == "defender":
        ours.append("Relief has come to the defence.")

    facts = we._player_facts(det, today)
    if facts and facts.get("side") == side:
        pts = we.ORATION_PTS.get(facts.get("oration") or "", 0.0)
        if pts > 0:
            ours.append("Your words to the host landed well.")
        elif pts < 0:
            ours.append("Your words to the host fell flat.")
        if facts.get("present"):
            ours.append("You stand with the host.")

    if _broke(conn, war, hosts, side):
        ours.append("Our chest is empty; the men go unpaid.")
    if foe_figures_known(conn, war, side) and _broke(conn, war, hosts, foe):
        theirs.append("Their chest is empty.")
    return {"ours": ours, "theirs": theirs}


# ----------------------------------------------------------------- the card

def _balance(conn, war, side):
    from db import war_engine
    # Our SIDE against theirs (leaders and allies), fogged by the lord's
    # knowledge of the foe - also when he fights as an ally (Argon F8/F2).
    ratio = war_engine.perceived_side_ratio(conn, war, side)
    risk, counsel = war_engine.counsel_for(ratio)
    if ratio is None:
        return {"unknown": True, "ours": None, "theirs": None,
                "line": "The marshal cannot count their banners.",
                "counsel": counsel, "risk": risk}
    r = max(0.0, float(ratio))
    ours = r / (r + 1.0)
    return {"unknown": False, "ours": round(ours, 4),
            "theirs": round(1.0 - round(ours, 4), 4),
            "line": counsel, "counsel": counsel, "risk": risk}


def _ally_names(war, side):
    names = we._det(war.get("detail")).get("ally_names") or {}
    return [we._strip(names.get(a) or a) for a in we.war_allies(war, side)]


def ally_line(war, side):
    """'You fight as an ally of X.' - the war card's line for a lord whose
    banners ride under another's (Realm Statecraft 3.2). No numbers."""
    det = we._det(war.get("detail"))
    leader = det.get("atk_name") if side == "attacker" else det.get("def_name")
    leader = we._strip(leader or _top(war, side))
    return (f"You fight as an ally of {leader}. Your banners ride in his "
            f"host; the orders and the terms of peace are his.")


def ally_entry(conn, war, side):
    """The Military book's entry for a war the lord fights as an ALLY: no
    orders, no terms (they are the leader's), the card read from our side."""
    from db import peace_terms
    d = peace_terms.demand_for(war, side)
    their = int(war["score"]) * (-1 if side == "attacker" else 1)
    return {"war_id": war["id"], "side": side, "ally": True,
            "losing_badly": their >= 40,
            "ally_line": ally_line(war, side),
            "demand_line": peace_terms.demand_sentence(d),
            "peace_offers": [], "host": None,
            "view": card(conn, war, side, role="ally")}


def ally_calls(conn, war, side, role="leader"):
    """The war card's calls to arms (Realm Statecraft 3.4): the lord's calls
    for this war still riding or awaiting the ally's word (names, never a
    figure), and whether he - the leader of this side - has an ally he may
    call now. {"pending": [{name, state, line}], "can_call": bool}. Reads
    db/alliances; writes nothing."""
    out = {"pending": [], "can_call": False}
    if role != "leader":
        return out
    try:
        from db import alliances
        st = alliances.load_state(conn)
        for c in sorted(st.get("calls", {}).values(),
                        key=lambda c: (c.get("day", 0), c.get("id", ""))):
            if c.get("war_id") != war["id"] or c.get("side") != side:
                continue
            if c.get("state") not in ("riding", "asked"):
                continue
            nm = alliances.title_name(conn, c.get("ally_top"))
            out["pending"].append({
                "name": nm, "state": c.get("state"),
                "line": (f"A call to arms rides to {nm}." if c.get("state") == "riding"
                         else f"{nm} has the call and has not yet answered.")})
        leader = _top(war, side)
        key = alliances.realm_key(conn, leader)
        ctx = we.WarContext(conn, _today(conn))
        for a in alliances.allies_of(conn, key):
            if not alliances.call_why(conn, war, side, a, ctx, st):
                out["can_call"] = True
                break
        out["has_allies"] = bool(alliances.allies_of(conn, key))
    except Exception as exc:
        print(f"[war_view] calls read skipped: {exc}")
    return out


def siege_fields(war):
    """P11b: the siege as DATA for the client to word ("before the town walls of X" / "before the keep of X"):
    stage ("town" | "castle"), approach ("town" | "outer_gate" | "castle": one stage only), the town's name and
    the day its wall fell (None while it holds, or with no town stage). None while no leaguer is or was sat."""
    sg = we._det((war or {}).get("detail")).get("siege") or {}
    if not sg.get("invest_day"):
        return None
    tfd = sg.get("town_fallen_day")
    return {"stage": sg.get("stage") or "castle", "approach": sg.get("approach") or "castle",
            "town_name": we._strip(sg.get("town_name") or ""),
            "town_fallen_day": int(tfd) if tfd else None, "fallen": bool(sg.get("fallen_day"))}


# --------------------------------------------------------------- the factors

def _works_conds(conn, lids):
    """Map built work key -> int condition for the first blob carrying it."""
    built = {}
    for lid in dict.fromkeys(x for x in lids if x):
        row = we._one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": lid})
        b = (we._det(row[0]).get("works") or {}).get("built") if row else None
        if isinstance(b, dict):
            for k, v in b.items():
                if k not in built and isinstance(v, dict) and v.get("condition") is not None:
                    built[k] = int(v["condition"])
    return built


def _fought_county(conn, war, det, hosts, today, mp):
    sg = det.get("siege") or {}
    if sg.get("invest_day") and not sg.get("fallen_day"):
        tgt = sg.get("target_title") or war.get("goal_title")
        tloc = sg.get("target_loc") or (we._county_fort(conn, tgt) if tgt else None)
        return (we._county_of(conn, tloc) if tloc else None) or (mp.county_of_title(conn, tgt) if tgt else "")
    ha, hd = hosts.get("attacker"), hosts.get("defender")
    if ha and hd and ha.get("state") != "disbanded" and hd.get("state") != "disbanded":
        try:
            ca = we.host_county_on(conn, ha, today)
            if ca and ca == we.host_county_on(conn, hd, today):
                return ca
        except Exception:
            pass
    gt = war.get("goal_title")
    return (mp.county_of_title(conn, gt) or "") if gt else ""


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def factors_view(conn, war, side, today, hosts):
    """Active own-side and publicly visible battlefield modifiers (fog-of-war
    safe; digit-free labels). Never leaks enemy chest, hidden works, secret
    edge, or an unbreached gate betrayal to the defender."""
    from db import conditions as _cond, econ as _econ, finance_engine as fe, manpower as mp
    out, det = [], we._det(war.get("detail"))
    sg = det.get("siege") or {}
    in_siege = bool(sg.get("invest_day") and not sg.get("fallen_day"))
    hm = hosts.get(side)
    live_h = hm if (hm and hm.get("state") != "disbanded") else None
    tid = (live_h.get("owner_title") if live_h else None) or _top(war, side)
    add = lambda k, lbl, tone: out.append({"key": k, "label": lbl, "tone": tone})

    # Own-side factors (strictly own side — never read for other(side)).
    state = _safe(lambda: fe._load_state(conn), {})
    if int(_safe(lambda: mp.missed_wage_months(conn, tid, fin_state=state), 0) or 0) > 0:
        add("unpaid", "Unpaid host", "bad")
    if live_h:
        est = (_econ.live_get(conn, "econ") if getattr(_econ, "_LIVE", False) else None)
        if est is None:
            er = _safe(lambda: we._one(conn, "MATCH (g:GameState) RETURN g.econ_state"))
            est = we._det(er[0]) if er and er[0] else {}
        hw = max(int(live_h.get("hungry_weeks") or 0),
                 int(((est.get("hosts") or {}).get(live_h.get("id")) or {}).get("hungry_weeks") or 0))
        if hw > 0:
            add("hungry", "Starving host", "bad")
        if we._det(live_h.get("detail")).get("blessed"):
            add("blessed", "Blessed banners", "good")
        cmd = _safe(lambda: we._battle_commander(conn, live_h))
        prim = live_h.get("commander_cid") or ""
        conds, sev = ([], 0)
        if cmd:
            conds = _safe(lambda: _cond.conditions_of(conn, cmd), []) or []
            sev = _cond.worst_sev(conds)
        if sev < 2 and prim and prim != cmd and _safe(lambda: we._one(
                conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false RETURN c.id", {"c": prim})):
            pconds = _safe(lambda: _cond.conditions_of(conn, prim), []) or []
            psev = _cond.worst_sev(pconds)
            if psev >= 4:
                conds, sev = pconds, psev
        if sev >= 2:
            wound = any(c.get("trait") == "Wounded" and _cond._sev_of(c) >= 2 for c in conds)
            add("commander_unfit",
                "Wounded commander" if wound else ("Gravely ill commander" if sev >= 3 else "Ailing commander"),
                "bad" if sev >= 3 else "warn")
    facts = _safe(lambda: we._player_facts(det, today, conn=conn, war=war), {})
    if facts and facts.get("side") == side and facts.get("destrier"):
        add("destrier", "Destrier mount", "good")
    own_w = _safe(lambda: _works_conds(conn, (mp.county_of_title(conn, tid), we._county_fort(conn, tid))), {}) or {}
    if own_w.get("armoury") is not None and own_w["armoury"] < 40:
        add("ruined_armoury", "Ruined armoury", "bad")
    if own_w.get("walls") is not None and own_w["walls"] < 40:
        add("ruined_walls", "Ruined walls", "bad")

    # Publicly observable battlefield and siege factors.
    cid = _safe(lambda: _fought_county(conn, war, det, hosts, today, mp), "") or ""
    if cid:
        crow = _safe(lambda: we._one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": cid}))
        cb = we._det(crow[0]) if crow and crow[0] else {}
        if cb.get("has_mountain"):
            add("mountain", "Mountain ground", "good" if side == "defender" else "warn")
        if cb.get("has_river"):
            add("river", "River ground", "good" if side == "defender" else "warn")
    if today > 0 and (_safe(lambda: we._siege_temp_c(conn, cid, today), 10.0) <= 2.0):
        add("winter", "Freezing winter", "bad" if side == "attacker" else "warn")
    if in_siege:
        if sg.get("breached"):
            add("walls_breached", "Walls breached", "good" if side == "attacker" else "bad")
        else:
            sg_t = sg.get("target_title") or war.get("goal_title")
            sg_loc = sg.get("target_loc") or (we._county_fort(conn, sg_t) if sg_t else None)
            sg_c = we._county_of(conn, sg.get("town_loc") or sg_loc) if (sg.get("town_loc") or sg_loc) else None
            sg_w = _safe(lambda: _works_conds(
                conn, (sg.get("town_loc"), sg_c or mp.county_of_title(conn, sg_t), sg_loc)), {}) or {}
            wk = "town_walls" if sg.get("stage") == "town" else "walls"
            if sg_w.get(wk) is not None and sg_w[wk] < 40:
                if side == "attacker":
                    add("siege_ruined_walls", "Enemy walls ruined", "good")
                elif not any(f["key"] == "ruined_walls" for f in out):
                    add("ruined_walls", "Ruined walls", "bad")
    go = sg.get("gate_opened") if isinstance(sg, dict) else None
    if isinstance(go, dict) and ((in_siege and side == "attacker" and we.gate_open_live(sg)) or go.get("breach")):
        add("gate_opened", "Gate betrayed" if go.get("breach") else "Gate unbarred",
            "good" if side == "attacker" else "bad")
    return out


def card(conn, war, side, role="leader"):
    from db import peace_terms
    today = _today(conn)
    hosts = we._hosts_of(conn, war["id"])
    d = peace_terms.demand_for(war, side)
    return {
        "role": role,
        "ally_line": ally_line(war, side) if role == "ally" else "",
        "allies": {"ours": _ally_names(war, side),
                   "theirs": _ally_names(war, other(side))},
        "calls": ally_calls(conn, war, side, role),
        "tide": {"demand": round(max(-100.0, min(100.0, d)), 1),
                 "white_band": WHITE_BAND,
                 "tide_line": peace_terms.demand_sentence(d)},
        "clock": _clock(conn, war, side, today, hosts),
        "balance": _balance(conn, war, side),
        "edge": edge_view(conn, war, side, today, hosts),
        "factors": factors_view(conn, war, side, today, hosts),
        "siege": siege_fields(war),
    }
