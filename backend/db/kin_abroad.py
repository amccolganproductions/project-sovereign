"""
kin_abroad.py - Epic C6 W3: KIN ABROAD, BOTH WAYS (c6b Part 5).

Kin married or fostered into another house, or serving in another's hall:
  * his own kin abroad (a daughter wed into B's court, a ward at C's), AND
  * the other houses' kin in HIS court (a wife born of B's house, a ward he
    fosters) - one record serves both readers (home_ruler / host_ruler).
They write home at a natural cadence through the ONE carrier pipeline
(carriers.dispatch_report, kind kin_report / kin_task; the model drafts the
letter, the frame names them 'of his own blood'), their heart pulled between
the house they were born to and the one they were given to. The lord may ask
them for envoy-like tasks (their diplomacy - clean, uncatchable) or spy work
(their intrigue - CATCHABLE, the kin_informant deed, a marriage strained, the
spy confined). At war, kin abroad of the enemy house are held (a RULING CONSORT
born of the enemy house is exempt unless estranged, caught spying, or the host
is Cruel - user 11-01).

ONE DOOR / ONE STORE (nothing here is a second system):
  * state: diplomacy_state["kin_abroad"] = {"meta": {...}, "recs": {kin: rec}}
    - zero new tables. Each rec is ENVOY-SHAPED (by / by_top / cid / to_top /
    to_cid / dest_fort / home_fort / task fields), so diplomacy's own task
    machinery (_validate_task, _begin_task, _task_odds, _apply_task - the six
    CK3 tasks, gifts from the chosen purse through purse.transfer, soundings
    into sounded_matches / sounded_alliances / ransom_terms) runs on it as it
    stands.
  * word: carriers.dispatch_report; arrest / hostage: dungeon.capture +
    apply_fate; deeds: deeds.record / deeds.learn.
  * no canned voice: every letter body is the model's (facts are DATA).

Catch-up: daily_step replays EVERY day crossed (monotonic cursor), discovery
runs once per call; N daily steps == one jump on a static world.
"""
import json
import zlib

REPORT_MIN, REPORT_MAX = 35, 75      # a kin writes home this often (days), by temper
KNOWN_DAYS = 45                      # an honoured guest's sight lasts this long
DISCOVER_EVERY = 7                   # the roll call of who is abroad is redone weekly
SPY_DAYS = 30                        # a spy work runs this long
CONTINUE_GRACE_DAYS = 14             # (+ twice the road) before an unanswered task idles
SILENT_BELOW = -15                   # loyalty balance: cool to birth kin -> no intelligence
ENVOY_OK_AT = -5                     # willing for envoy tasks at or above
SPY_OK_AT = 10                       # willing to spy at or above
CATCH_LO, CATCH_HI = 0.015, 0.22     # weekly catch chance clamp
SPY_TASKS = ("spy_watch", "spy_plots")
MODES = ("letters_home", "envoy_task", "spy_work", "silent")
NPC_TASK_P = 0.20                    # a month: an NPC ruler sets an at-ease kin a task
NPC_SPY_P = 0.10                     # ... or asks a disloyal one in a rival / player court to spy
_RULER_RANK = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}


# ------------------------------------------------------------------ plumbing

def _kg(conn):
    """The kin graph: the pass memo inside a tick pass, else built afresh (the
    memo answers None outside a pass)."""
    from db import kin
    return kin.graph(conn) or kin.graph.__wrapped__(conn)


def _dp():
    from db import diplomacy
    return diplomacy


def _om():
    from db import officer_missions
    return officer_missions


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _minute(day):
    return int(day) * 1440 + 600


def _tok(cid):
    from db import word
    return word.tok(cid)


def _name(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row and row[0] else "") or ""


def _guard(label, fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception as exc:
        print(f"[kin_abroad] {label} skipped: {exc}")
        return None


def _traits(conn, cid):
    return _dp()._traits_of(conn, cid)


def _kin_state(st):
    ka = st.get("kin_abroad")
    if not isinstance(ka, dict):
        ka = st["kin_abroad"] = {}
    if not isinstance(ka.get("meta"), dict):
        ka["meta"] = {}
    if not isinstance(ka.get("recs"), dict):
        ka["recs"] = {}
    ka["meta"].setdefault("cursor", 0)
    ka["meta"].setdefault("disc_day", 0)
    ka["meta"].setdefault("month", 0)
    ka["meta"].setdefault("offers_month", 0)
    return ka


def recs_of(conn, st=None):
    """Copies of every record, by kin cid."""
    st = st if st is not None else _dp().load_state(conn)
    return json.loads(json.dumps(_kin_state(st)["recs"]))


# ----------------------------------------------------------------- discovery

def _rulers(g):
    """{cid} of the houses' heads: a soul who holds a county or better."""
    om = _om()
    out = set()
    for tid, h in g["holder"].items():
        if h and om._TIER_RANK.get(g["tier"].get(tid) or "", 0) >= 1:
            out.add(h)
    return out


def _head_of(kg, rulers, cid):
    """The ruler who answers for a soul: himself, else the first ruler among
    his parents (ALL edges - a dead father still names the house) or siblings."""
    if cid in rulers:
        return cid
    from db import kin
    cand = sorted((set(kg.pp.get(cid, ())) | set(kg.cc.get(cid, ()))) - kg.dead)
    cand += sorted(kin.g_siblings(kg, cid))
    for c in cand:
        if c in rulers:
            return c
    return ""


def _birth_head(kg, rulers, cid):
    """The head of the house he was BORN to: parents first (living ones; a
    dead father hands the house to a sibling), then siblings."""
    from db import kin
    cand = sorted(set(kg.pp.get(cid, ())) | set(kg.cc.get(cid, ())))
    cand = [c for c in cand if c not in kg.dead] + sorted(kin.g_siblings(kg, cid))
    for c in cand:
        if c in rulers:
            return c
    return ""


def discover_kin_abroad(conn, day_ord):
    """-> [{"cid", "kind": spouse|ward|squire, "home_ruler", "host_ruler",
    "spouse"}] - batched: the kin graph (one pass), the political graph (one
    pass), a handful of queries; never one query per soul."""
    from db import kin
    om = _om()
    kg = _kg(conn)
    g = om._graph(conn)
    rulers = _rulers(g)
    out = {}
    # 1. married out / married in. The wife goes to her husband's house (a
    # matrilineal marriage sends the husband): she is the one abroad.
    seen = set()
    for a, b, mat, ga, gb in _rows(
            conn, "MATCH (a:Character)-[m:MARRIED_TO]->(b:Character) "
                  "WHERE NOT coalesce(a.is_dead, false) AND NOT coalesce(b.is_dead, false) "
                  "RETURN a.id, b.id, coalesce(m.matrilineal, false), a.gender, b.gender "
                  "ORDER BY a.id, b.id"):
        for x, y, gx in ((a, b, ga), (b, a, gb)):
            fem = str(gx or "").lower().startswith("f")
            if x in seen or x in rulers or (fem == bool(mat)):
                continue
            home = _birth_head(kg, rulers, x)
            host = _head_of(kg, rulers, y)
            if home and host and home != host:
                seen.add(x)
                out[x] = {"cid": x, "kind": "spouse", "home_ruler": home,
                          "host_ruler": host, "spouse": y}
    # 2. wards abroad: a living minor, a fosterage deed, the foster parent's house
    ward_ids = {}
    deed_rows = _rows(conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                            "WHERE ((d.kind = 'fosterage' AND r.role = 'actor') "
                            "OR (d.kind = 'squire_service' AND r.role = 'actor')) "
                            "AND coalesce(c.is_dead, false) = false "
                            "RETURN c.id, d.id, d.kind ORDER BY d.id LIMIT 4000")
    for cid, did, dkind in deed_rows:
        ward_ids[did] = (cid, dkind)
    if ward_ids:
        masters = {}
        for cid, did, role in _rows(
                conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) WHERE d.id IN $ids "
                      "AND (r.role = 'foster_parent' OR r.role = 'knight') "
                      "RETURN c.id, d.id, r.role ORDER BY d.id, c.id", {"ids": sorted(ward_ids)}):
            masters.setdefault(did, cid)
        # one read each for every ward's service / council seat and every master's
        # council seat (no per-deed Kuzu queries inside the loop)
        _wrow = {c: (a or "", b or "") for c, a, b in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, "
                  "coalesce(c.serves_cid, ''), coalesce(c.council_of, '')",
            {"ids": sorted({w for w, _k in ward_ids.values()} | set(masters.values()))})}
        for did in sorted(ward_ids):
            ward, dkind = ward_ids[did]
            master = masters.get(did)
            if not master or ward in kg.dead or ward in out or ward in rulers or master in kg.dead:
                continue
            row = _wrow.get(ward)
            if dkind == "squire_service" and row and row[0] != master:
                continue                       # the service ended
            host = _head_of(kg, rulers, master)
            if not host:
                co = (_wrow.get(master) or ("", ""))[1]
                host = co if co in rulers else ""
            home = _birth_head(kg, rulers, ward)
            if not (host and home) or host == home:
                continue
            if dkind == "fosterage":
                from db import dungeon
                age = dungeon._age(conn, ward)
                if age is None or not (7 <= age < 16):
                    continue
            out[ward] = {"cid": ward, "kind": "ward" if dkind == "fosterage" else "squire",
                         "home_ruler": home, "host_ruler": host, "spouse": ""}
    return [out[k] for k in sorted(out)]


def _seat_cache(conn):
    cache = {}

    def seat(ruler):
        if ruler not in cache:
            cache[ruler] = _om()._seat_fort(conn, ruler) or ""
        return cache[ruler]
    return seat


def refresh(conn, st, day_ord, force=False):
    """Redo the roll call (weekly, or `force`d at a war): new kin are entered,
    those no longer abroad (died, came home, divorced) are struck, a changed
    ruler on either side is followed. Task state survives. In memory on `st`."""
    ka = _kin_state(st)
    meta = ka["meta"]
    day_ord = int(day_ord)
    if not force and int(meta.get("disc_day") or 0) and \
            day_ord - int(meta["disc_day"]) < DISCOVER_EVERY:
        return ka["recs"]
    found = discover_kin_abroad(conn, day_ord)
    om = _om()
    g = om._graph(conn)
    seat = _seat_cache(conn)
    recs = ka["recs"]
    now = {f["cid"]: f for f in found}
    for cid in sorted(set(recs) - set(now)):
        _drop(conn, recs, cid, day_ord)
    for cid in sorted(now):
        f = now[cid]
        r = recs.get(cid)
        home_top, host_top = om._top_title_of(g, f["home_ruler"]), om._top_title_of(g, f["host_ruler"])
        if not (home_top and host_top):
            if r:
                _drop(conn, recs, cid, day_ord)
            continue
        if r is None:
            r = recs[cid] = {
                "id": f"kin_{cid}", "cid": cid, "state": "posted",
                "since": day_ord, "arrive_day": day_ord, "mode": "letters_home",
                "task": "", "task_target": "", "task_arg": {}, "task_due_day": 0,
                "task_started_day": 0, "task_pending": None, "awaiting_continue": False,
                "awaiting_since": 0, "last_outcome": "", "defected": "", "turned_by": "",
                "gift_held": 0, "next_letter_day": 0, "held_war": "", "caught_day": 0,
                "informant_deed": ""}
        old_host = r.get("host_ruler")
        r.update({"kind": f["kind"], "by": f["home_ruler"], "home_ruler": f["home_ruler"],
                  "host_ruler": f["host_ruler"], "to_cid": f["host_ruler"],
                  "spouse": f["spouse"], "by_top": home_top, "home_top": home_top,
                  "to_top": host_top, "host_top": host_top,
                  "home_fort": seat(f["home_ruler"]), "dest_fort": seat(f["host_ruler"])})
        if old_host and old_host != f["host_ruler"] and r.get("task"):
            _end_task(conn, r, day_ord)
        if not r.get("next_letter_day"):
            r["next_letter_day"] = day_ord + _letter_gap(conn, r, day_ord, first=True)
    meta["disc_day"] = day_ord
    return recs


def _drop(conn, recs, cid, day):
    r = recs.pop(cid, None)
    if r and int(r.get("gift_held") or 0) > 0:
        _guard("gift refund", _dp()._refund_gift, conn, r, int(day))


def _end_task(conn, r, day):
    if int(r.get("gift_held") or 0) > 0:
        _guard("gift refund", _dp()._refund_gift, conn, r, int(day))
    r.update({"task": "", "task_target": "", "task_arg": {}, "task_due_day": 0,
              "task_pending": None, "awaiting_continue": False,
              "mode": "letters_home" if r.get("mode") != "silent" else "silent"})


# -------------------------------------------------- heart: loyalty & recipient

def loyalty_balance(conn, r):
    """How much the kin still belongs to the house they were born to: regard of
    the family recipient less 0.85 of the regard of the spouse (or host);
    +15 if the marriage is neglected / cruel; -20 if Loyal and happily wed."""
    om = _om()
    kin = r["cid"]
    rec = r.get("recipient") or r["home_ruler"]
    other = r.get("spouse") or r["host_ruler"]
    op_home = om.rel(conn, kin, rec, "opinion")
    op_sp = om.rel(conn, kin, other, "opinion")
    lb = op_home - 0.85 * max(0, op_sp)
    if op_sp < -20:
        lb += 15
    if "Loyal" in _traits(conn, kin) and op_sp >= 40:
        lb -= 20
    return lb


def _family_recipient(conn, kg, kin_cid, home_ruler):
    """Who in the birth house the letter is addressed to: a living parent at
    home he still loves (> -20), else the closest sibling at home (> -10),
    else the ruler himself. A kin writes to family, not to an office."""
    from db import kin
    om = _om()
    home_fort = om._seat_fort(conn, home_ruler)
    for cand in sorted(set(kg.pp.get(kin_cid, ())) | set(kg.cc.get(kin_cid, ()))):
        if cand in kg.dead or cand == kin_cid:
            continue
        if om._fort_of(conn, cand) == home_fort and om.rel(conn, kin_cid, cand, "opinion") > -20:
            return cand
    for cand in sorted(kin.g_siblings(kg, kin_cid)):
        if cand == kin_cid:
            continue
        if om._fort_of(conn, cand) == home_fort and om.rel(conn, kin_cid, cand, "opinion") > -10:
            return cand
    return home_ruler


def _letter_gap(conn, r, d, first=False):
    om = _om()
    other = r.get("spouse") or r["host_ruler"]
    op_sp = om.rel(conn, r["cid"], other, "opinion")
    op_home = om.rel(conn, r["cid"], r["home_ruler"], "opinion")
    base = 55
    if op_sp < 0 or op_home >= 40:
        base -= 15                       # homesick, mistreated or fond of home
    elif op_sp >= 40:
        base += 15                       # content where she is
    jitter = int((h01(f"kin_gap|{r['cid']}|{d}|{int(first)}") - 0.5) * 30)
    return int(_clamp(base + jitter, REPORT_MIN, REPORT_MAX))


def _refresh_mode(conn, r):
    """silent <-> letters_home by the heart (with a little hysteresis)."""
    if r["mode"] in ("envoy_task", "spy_work"):
        return
    if r.get("caught_day") and not r.get("freed"):
        return
    lb = loyalty_balance(conn, r)
    if r["mode"] != "silent" and lb < SILENT_BELOW:
        r["mode"] = "silent"
    elif r["mode"] == "silent" and lb >= SILENT_BELOW + 5:
        r["mode"] = "letters_home"


# ------------------------------------------------------------------- sending

def _to_fort(conn, who, r):
    om = _om()
    return om._seat_fort(conn, who) or om._fort_of(conn, who) or r.get("home_fort") or ""


def _send(conn, st, r, d, kind, payload, recipient=None, false_report=False):
    from db import carriers
    rec = recipient or r["home_ruler"]
    return carriers.dispatch_report(
        conn, kind=kind, source_kind="kin_abroad", source_cid=r["cid"],
        viewer_cid=r["home_ruler"], recipient_cid=rec,
        from_fort=r.get("dest_fort") or "", to_fort=_to_fort(conn, rec, r),
        sent_day=int(d), payload=payload, subject_top=r.get("host_top") or "",
        false_report=false_report, st=st)


def _write_home(conn, st, r, d, ctx):
    """The natural letter: an honoured guest's sight of that court - the realm
    KNOWN, the host's regard of the house, the SIGNS of a war being prepared -
    and, now and then, a quick ear catches a secret / the aim of that war."""
    from db import realm_knowledge as rk
    om = _om()
    dp = _dp()
    host, top = r["host_ruler"], r["host_top"]
    pl = {"known": True, "known_days": KNOWN_DAYS, "facts": []}
    op = om.rel(conn, host, r["home_ruler"], "opinion")
    pl["facts"].append(
        f"{_tok(host)}, who rules that court, regards your house "
        + ("warmly." if op >= 40 else "kindly." if op >= 10 else
           "coolly." if op > -10 else "with ill will."))
    amb = _guard("sight of war", rk.inspect_court_ambition, conn, top, "signs")
    if amb and amb.get("signs"):
        pl["intent"] = {"level": "signs", "attacker_top": top,
                        "stage": amb.get("stage") or "", "signs": list(amb["signs"])}
        pl["facts"].append("She saw signs at that court that war is being prepared.")
    intr = om._skill(conn, r["cid"], "intrigue")
    if h01(f"kin_overhear|{r['cid']}|{d}") < 0.04 + 0.005 * intr:
        sure = _guard("overhear war", rk.inspect_court_ambition, conn, top, "sure")
        if sure:
            pl["intent"] = {"level": "sure", "attacker_top": top,
                            "target_top": sure.get("target_top") or "",
                            "cause": sure.get("cause") or "", "stage": sure.get("stage") or "",
                            "signs": list(sure.get("signs") or [])}
            pl["facts"].append("She overheard whom that war is meant for, and why.")
        else:
            hit = _guard("overhear deed", dp._overhear_pick, conn, _pseudo(r), d)
            if hit:
                pl["deed_ids"] = [hit["deed_id"]]
                if hit["kind"] not in dp._PLOT_DEED_KINDS:
                    pl["secrets"] = [{"about_cid": hit["about"], "kind": hit["kind"],
                                      "deed_id": hit["deed_id"]}]
                pl["facts"].append("She overheard a secret of that court that touches "
                                   "your house, and set it in her letter.")
    _send(conn, st, r, d, "kin_report", pl, recipient=r.get("recipient") or r["home_ruler"])


def _pseudo(r):
    """The record already is envoy-shaped; diplomacy's helpers read 'by'/'dest_fort'."""
    return r


# ------------------------------------------------------------------ the asks

def _band_word(conn, viewer, cid, skill):
    try:
        from db import skills
        if skills.knows_skill(conn, viewer, cid, skill):
            return skills.skill_word(skill, skills.skill_of(conn, cid, skill))
    except Exception:
        pass
    return ""


def _courier(conn, r):
    try:
        return int(_dp().courier_days(conn, r.get("home_fort"), r.get("dest_fort")))
    except Exception:
        return 1


def _order(conn, st, r, by_cid, mode, task, target, arg, d):
    """Validate and queue an ask: it rides the road and is weighed by the kin
    when it ARRIVES. -> (ok, reason, arrive_day)."""
    dp = _dp()
    if r.get("home_ruler") != by_cid:
        return False, "she is not of your house abroad", 0
    from db import dungeon
    if (r.get("held_war") or r.get("state") != "posted" or dungeon.edge_of(conn, r["cid"])
            or (r.get("caught_day") and not r.get("freed"))):
        return False, "she is held and cannot be reached", 0
    if mode == "envoy_task" and _om()._at_war(conn, _om()._graph(conn), r.get("home_top") or "",
                                              r.get("host_top") or ""):
        return False, "the houses are at war; she can do no envoy's work there", 0
    if r.get("task_pending"):
        return False, "an ask of yours is already on the road to her", 0
    if mode == "envoy_task":
        why = dp._validate_task(conn, r, task, target, arg, by_cid)
        if why:
            return False, why, 0
    elif mode == "spy_work":
        if task not in SPY_TASKS:
            return False, "no such work", 0
    else:
        return False, "no such ask", 0
    arrive = int(d) + _courier(conn, r)
    r["task_pending"] = {"mode": mode, "task": task, "target": target or "",
                         "arg": dict(arg or {}), "effective_day": arrive,
                         "ordered_day": int(d)}
    r["awaiting_continue"] = False
    return True, "", arrive


def ask_kin_abroad(conn, by_cid, kin_cid, mode, *, task="", target_cid="", arg=None,
                   day_ord=None):
    """The lord asks his kin abroad for an envoy task (mode "envoy_task": one
    of diplomacy.ENVOY_TASKS, rolled on HER diplomacy - clean, uncatchable)
    or for spy work (mode "spy_work": task "spy_watch" | "spy_plots", rolled
    on HER intrigue - CATCHABLE). `arg` / `target_cid` as diplomacy.
    set_envoy_task. The request rides the road; she answers by her own heart
    when it reaches her (a refusal rides back). -> {"ok", "reason", "lines",
    "effective_day"}."""
    dp = _dp()
    day = dp._today(conn) if day_ord is None else int(day_ord)
    st = dp.load_state(conn)
    r = _kin_state(st)["recs"].get(kin_cid)
    if not r:
        return {"ok": False, "reason": "no such kinswoman abroad", "lines": []}
    ok, why, eff = _order(conn, st, r, by_cid, mode, task, target_cid or "", arg or {}, day)
    if not ok:
        return {"ok": False, "reason": why, "lines": []}
    dp.save_state(conn, st)
    n = max(0, eff - day)
    return {"ok": True, "reason": "", "effective_day": eff,
            "lines": [f"Your request rides to {_name(conn, kin_cid) or 'your kinswoman'}; "
                      + ("it will reach her at once." if n == 0 else
                         f"it should reach her in {n} day{'s' if n != 1 else ''}.")]}


def continue_kin_task(conn, by_cid, kin_cid, continue_flag, *, next_task="improve_relations",
                      target_cid="", arg=None, day_ord=None):
    """Answer a kin who awaits the lord's leave after a task: press on with
    the same (continue_flag True; a gift must be named again) or set another."""
    dp = _dp()
    day = dp._today(conn) if day_ord is None else int(day_ord)
    st = dp.load_state(conn)
    r = _kin_state(st)["recs"].get(kin_cid)
    if not r or r.get("home_ruler") != by_cid:
        return {"ok": False, "reason": "no such kinswoman abroad", "lines": []}
    if not r.get("awaiting_continue") or not dp.report_heard(conn, r.get("report_id"), st):
        return {"ok": False, "reason": "she awaits no word of yours", "lines": []}
    mode = "spy_work" if r.get("task") in SPY_TASKS else "envoy_task"
    if continue_flag:
        task = r.get("task") or "improve_relations"
        target = target_cid or r.get("task_target") or ""
        a = dict(arg or {}) or dict(r.get("task_arg") or {})
        if task == "carry_gifts" and not (arg or {}).get("gift_d"):
            return {"ok": False, "reason": "name the gift again", "lines": []}
    else:
        task, target, a = next_task or "improve_relations", target_cid or "", dict(arg or {})
        mode = "spy_work" if task in SPY_TASKS else "envoy_task"
    ok, why, eff = _order(conn, st, r, by_cid, mode, task, target, a, day)
    if not ok:
        return {"ok": False, "reason": why, "lines": []}
    dp.save_state(conn, st)
    return {"ok": True, "reason": "", "effective_day": eff,
            "lines": [f"Your answer rides to {_name(conn, kin_cid) or 'your kinswoman'}."]}


def _willing(conn, r, mode):
    """Her own heart's answer to an ask. -> (bool, why-word)."""
    om = _om()
    lb = loyalty_balance(conn, r)
    tr = _traits(conn, r["cid"])
    other = r.get("spouse") or r["host_ruler"]
    op_sp = om.rel(conn, r["cid"], other, "opinion")
    if mode == "envoy_task":
        return lb >= ENVOY_OK_AT, "her heart is with her new house"
    if {"Honest", "Loyal"} <= tr and op_sp > 15:
        return False, "she will not betray the house she has married into"
    if lb >= SPY_OK_AT:
        return True, ""
    if tr & {"Deceitful", "Schemer", "Vengeful"} and op_sp < 10:
        return True, ""
    return False, "her heart is not in it"


def _on_ask_arrived(conn, st, r, d, ctx):
    pend = r.get("task_pending") or {}
    r["task_pending"] = None
    mode, task = pend.get("mode"), pend.get("task")
    by = r["home_ruler"]
    ok, why = _willing(conn, r, mode)
    if not ok:
        _send(conn, st, r, d, "kin_task", {
            "facts": [f"{_tok(r['cid'])} was asked to take up "
                      + ("a task of diplomacy" if mode == "envoy_task" else "spy work")
                      + f" at the court of {_tok(r['host_ruler'])}, and has refused: {why}."],
            "task_result": {"task": task, "outcome": "refused", "await_continue": False,
                            "kin_cid": r["cid"]}}, recipient=by)
        return
    dp = _dp()
    if mode == "envoy_task":
        dp._begin_task(conn, st, r, task, pend.get("target") or "", pend.get("arg") or {}, d)
        r["mode"] = "envoy_task"
    else:
        r.update({"mode": "spy_work", "task": task, "task_target": pend.get("target") or "",
                  "task_arg": {}, "task_started_day": int(d), "task_due_day": int(d) + SPY_DAYS,
                  "awaiting_continue": False, "informant_deed": ""})


# -------------------------------------------------------------- task results

def _kin_skill_odds(conn, r, d):
    om = _om()
    kin_int = om._skill(conn, r["cid"], "intrigue")
    watch = _host_watch(conn, r["host_ruler"])
    p_s = _clamp(0.40 + 0.035 * (kin_int - 0.5 * watch), 0.15, 0.80)
    p_p = min(0.25, max(0.0, 1.0 - p_s - 0.10))
    return p_s, p_p


def _host_watch(conn, host):
    om = _om()
    sm = om.seat_holder(conn, host, "spymaster")
    if sm:
        # a spymaster imprisoned, abroad or on his own errand does not watch the court
        # (the player's is read through the one source, dungeon._spymaster_at_home)
        from db import dungeon
        if host != _dp().player_id(conn) or dungeon._spymaster_at_home(conn, host):
            return om._skill(conn, sm, "intrigue")
    return max(2, om._skill(conn, host, "intrigue") // 2)


def _finish(conn, st, r, d, facts, task, outcome, extra=None, send=True):
    """A task is over: the lord is told (and asked to continue); an NPC lord
    lets her go back to her letters."""
    dp = _dp()
    by = r["home_ruler"]
    pid = dp.player_id(conn)
    r["last_outcome"] = outcome
    r["task_due_day"] = 0
    pl = {"facts": facts, "task_result": {"task": task, "outcome": outcome,
                                          "await_continue": by == pid, "kin_cid": r["cid"]}}
    pl.update(extra or {})
    if by == pid:
        r["awaiting_continue"] = True
        r["awaiting_since"] = int(d)
        r["await_until"] = int(d) + CONTINUE_GRACE_DAYS + 2 * _courier(conn, r)
    else:
        _end_task(conn, r, d)
    if send:
        # the outcome stays on the carrier until it is delivered (diplomacy.report_heard)
        r["report_id"] = (_send(conn, st, r, d, "kin_task", pl, recipient=by) or {}).get("id") or ""


def _resolve_envoy_task(conn, st, r, d):
    dp = _dp()
    task, due = r["task"], int(r["task_due_day"])
    p_s, p_p = dp._task_odds(conn, r, task, r["host_ruler"])
    roll = h01(f"kin_task|{r['cid']}|{due}")
    outcome = "success" if roll < p_s else "partial" if roll < p_s + p_p else "failure"
    facts = dp._apply_task(conn, st, r, task, outcome, r["host_ruler"], d)
    _finish(conn, st, r, d, facts, task, outcome)


def _mint_informant(conn, r, d):
    """The kin_informant deed: she carried word out of the host's house. Secret;
    she knows it first-hand, her birth house learns it with her letter."""
    if r.get("informant_deed"):
        return r["informant_deed"]
    from db import deeds
    did = deeds.record(conn, "kin_informant", r["cid"], victim_id=r["host_ruler"],
                       beneficiary_ids=[r["home_ruler"]], minute=_minute(d),
                       fort_id=r.get("dest_fort") or "",
                       deed_id=f"deed_kin_informant_{r['cid']}_{int(d)}",
                       ref_id=r["id"], teach_doers=True)
    r["informant_deed"] = str(did or "")
    return r["informant_deed"]


def _resolve_spy(conn, st, r, d):
    from db import realm_knowledge as rk
    dp = _dp()
    task = r["task"]
    top = r["host_top"]
    p_s, p_p = _kin_skill_odds(conn, r, d)
    roll = h01(f"kin_spy|{r['cid']}|{r['task_due_day']}")
    outcome = "success" if roll < p_s else "partial" if roll < p_s + p_p else "failure"
    name = _tok(r["cid"])
    facts = [f"{name} was set to watch the court of {_tok(r['host_ruler'])}; it went "
             + ("well." if outcome == "success" else "only in part." if outcome == "partial"
                else "badly.")]
    extra = {}
    if outcome != "failure":
        fig = _guard("figures", rk.snapshot_figures, conn, top)
        extra = {"known": True, "known_days": KNOWN_DAYS}
        if fig:
            extra["figures"] = fig
        if outcome == "success":
            if task == "spy_watch":
                sure = _guard("sure", rk.inspect_court_ambition, conn, top, "sure")
                if sure:
                    extra["intent"] = {"level": "sure", "attacker_top": top,
                                       "target_top": sure.get("target_top") or "",
                                       "cause": sure.get("cause") or "",
                                       "stage": sure.get("stage") or "",
                                       "signs": list(sure.get("signs") or [])}
                    facts.append("She learned whom that court means to make war on, and why.")
            else:
                hit = _guard("plot", dp._overhear_pick, conn, r, d)
                if hit:
                    extra["deed_ids"] = [hit["deed_id"]]
                    if hit["kind"] not in dp._PLOT_DEED_KINDS:
                        extra["secrets"] = [{"about_cid": hit["about"], "kind": hit["kind"],
                                             "deed_id": hit["deed_id"]}]
                    facts.append("She found a secret of that court, and a plot in it.")
        did = _guard("informant deed", _mint_informant, conn, r, d)
        if did:
            extra.setdefault("deed_ids", [])
            if did not in extra["deed_ids"]:
                extra["deed_ids"].append(did)
        facts.append("She has been carrying word out of her husband's house." if r.get("spouse")
                     else "She has been carrying word out of that house.")
    else:
        # a bungled watch is watched in turn: the catch roll once more, doubled
        if h01(f"kin_botch|{r['cid']}|{d}") < min(CATCH_HI * 2, 2 * _catch_p(conn, r)):
            # one report rides home, not two: the catch is the news (_caught sends it)
            _finish(conn, st, r, d, facts, task, outcome, send=False)
            _caught(conn, st, r, d)
            return
    _finish(conn, st, r, d, facts, task, outcome, extra)


def _catch_p(conn, r):
    om = _om()
    kin_int = om._skill(conn, r["cid"], "intrigue")
    p = 0.05 + 0.008 * (_host_watch(conn, r["host_ruler"]) - kin_int)
    if r.get("task") == "spy_plots":
        p += 0.06
    return _clamp(p, CATCH_LO, CATCH_HI)


# ------------------------------------------------------------ being caught

def watch_court(conn, st, r, d):
    """The weekly watch on a spying kin (called by daily_step, over EVERY court
    - the officer_missions loop only watches the player's)."""
    if h01(f"kin_watch|{r['cid']}|{d}") < _catch_p(conn, r):
        _caught(conn, st, r, d)
        return True
    return False


def _caught(conn, st, r, d):
    """Found out: the deed is known to the host, his spymaster and the husband;
    the marriage strained; she is confined; word rides home."""
    from db import deeds, dungeon
    dp = _dp()
    om = _om()
    cid, host, home, spouse = r["cid"], r["host_ruler"], r["home_ruler"], r.get("spouse") or ""
    did = _guard("informant deed", _mint_informant, conn, r, d)
    hsm = om.seat_holder(conn, host, "spymaster")
    if did:
        for k in (host, hsm, spouse):
            if k and k != cid:
                _guard("host learns", deeds.learn, conn, k, did, "evidence", _minute(d),
                       queue=False, feel=True)
    if spouse:
        dp._bump_rel(conn, "OPINION_OF", spouse, cid, -30)
        dp._bump_rel(conn, "TRUST_OF", spouse, cid, -35)
    dp._bump_rel(conn, "OPINION_OF", host, cid, -25)
    dp._bump_rel(conn, "OPINION_OF", host, home, -20)
    cruel = bool(_traits(conn, host) & {"Cruel", "Vengeful"})
    taken = _guard("capture", dungeon.capture, conn, cid, r["host_top"], int(d), "kin_spying")
    if taken:
        fate = "cell" if cruel else "house_arrest"
        res = _guard("confine", dungeon.apply_fate, conn, host, cid, fate, by="ai", day=int(d))
        if not (res and res.get("ok")) and fate == "cell":
            _guard("confine house", dungeon.apply_fate, conn, host, cid, "house_arrest",
                   by="ai", day=int(d))
    if int(r.get("gift_held") or 0) > 0:
        _guard("gift refund", dp._refund_gift, conn, r, int(d))
    r.update({"mode": "silent", "caught_day": int(d), "task": "", "task_target": "",
              "task_arg": {}, "task_due_day": 0, "task_pending": None,
              "awaiting_continue": False, "informant_deed": "", "freed": False})
    facts = [f"{_tok(cid)} has been found carrying word out of {_tok(host)}'s house, and is "
             "confined under guard."]
    pid = dp.player_id(conn)
    r["report_id"] = (_send(conn, st, r, d, "kin_task", {"facts": facts, "task_result": {
        "task": "spy", "outcome": "caught", "await_continue": False, "kin_cid": cid}},
        recipient=home) or {}).get("id") or ""
    if host == pid:
        _tell_court(conn, r, d, [
            f"{_tok(cid)}, who came to your court of {_tok(home)}'s house, has been found "
            "carrying word out of it; she is confined."])


def _tell_court(conn, r, d, facts):
    """News inside the player's own keep reaches him by his people (word)."""
    from db import word
    om = _om()
    sm = om.seat_holder(conn, r["host_ruler"], "spymaster")
    _guard("court word", word.send_word, conn, facts=facts, subjects=[r["cid"]],
           origin_id=r.get("dest_fort") or "", scope="household", kind="kin_caught",
           bearer=sm or None, at_minute=_minute(d))


# ------------------------------------------------------------------- at war

def _estranged(conn, r):
    om = _om()
    cid, host = r["cid"], r["host_ruler"]
    return om.rel(conn, host, cid, "opinion") <= -25 and om.rel(conn, cid, host, "opinion") <= -25


def consort_exempt(conn, r):
    """A RULING CONSORT (the host ruler's own spouse) born of the enemy house
    is not held - unless estranged, caught spying, or the host is Cruel."""
    if r.get("kind") != "spouse" or r.get("spouse") != r.get("host_ruler"):
        return False
    if r.get("caught_day") or _estranged(conn, r):
        return False
    if "Cruel" in _traits(conn, r["host_ruler"]):
        return False
    return True


def _hold(conn, st, r, d, war_id):
    from db import dungeon
    dp = _dp()
    cid, host = r["cid"], r["host_ruler"]
    if dungeon.edge_of(conn, cid):
        return False
    if not _guard("hostage capture", dungeon.capture, conn, cid, r["host_top"], int(d),
                  "war_hostage", war_id or ""):
        return False
    _guard("hostage house", dungeon.apply_fate, conn, host, cid, "house_arrest", by="ai",
           day=int(d))
    if int(r.get("gift_held") or 0) > 0:
        _guard("gift refund", dp._refund_gift, conn, r, int(d))
    r.update({"held_war": war_id or "war", "mode": "silent", "task": "", "task_target": "",
              "task_arg": {}, "task_due_day": 0, "task_pending": None,
              "awaiting_continue": False})
    if host == dp.player_id(conn):
        _tell_court(conn, r, d, [
            f"{_tok(cid)}, of the house now at war with you, was placed under house guard "
            "in your keep the day war was declared, until you rule on her."])
    return True


def _weigh_war(conn, st, g, d, war_id="", only_pair=None):
    """Every kin abroad whose two houses stand on opposite sides of a war: held
    unless a ruling consort in good standing."""
    om = _om()
    held = 0
    for cid, r in sorted(_kin_state(st)["recs"].items()):
        if r.get("held_war"):
            continue
        at_war = om._at_war(conn, g, r["home_top"], r["host_top"])
        if not at_war:
            r.pop("war_weighed", None)
            continue
        if r.get("war_weighed"):
            continue
        r["war_weighed"] = int(d)
        if consort_exempt(conn, r):
            continue
        # a war joined or met mid-way (an ally, a kin arriving) still has its id:
        # the hostage is freed with that war's peace
        if _hold(conn, st, r, d, war_id or _dp().war_between(conn, g, r["home_top"], r["host_top"])):
            held += 1
    return held


def on_war_declared(conn, attacker_top, defender_top, day_ord, war_id=""):
    """The hook in war_engine._declare_war: both directions at once (a held
    kin is the host's hostage; a ruling consort in good standing is not)."""
    dp = _dp()
    om = _om()
    st = dp.load_state(conn)
    refresh(conn, st, day_ord, force=True)
    g = om._graph(conn)
    n = _weigh_war(conn, st, g, int(day_ord), war_id)
    dp.save_state(conn, st)
    return n


# ----------------------------------------------------------------- the pass

def _prime(conn, st):
    """One read for who lives and who is a prisoner among the records."""
    recs = _kin_state(st)["recs"]
    ids = sorted(recs)
    if not ids:
        return set(), set()
    dead = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                                      "AND coalesce(c.is_dead, false) = true RETURN c.id",
                                {"ids": ids})}
    held = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(t:TitleNode) "
                                      "WHERE c.id IN $ids RETURN c.id", {"ids": ids})}
    return dead, held


def _day(conn, st, r, d, ctx):
    """One day of one kin (cheap integer checks first)."""
    pend = r.get("task_pending")
    if isinstance(pend, dict) and d >= int(pend.get("effective_day") or 0):
        _on_ask_arrived(conn, st, r, d, ctx)
    if r.get("awaiting_continue"):
        if d >= int(r.get("await_until") or 0):
            _end_task(conn, r, d)               # unanswered: she keeps to her letters
        return
    due = int(r.get("task_due_day") or 0)
    if r["mode"] == "envoy_task" and due and d >= due:
        _resolve_envoy_task(conn, st, r, d)
        return
    if r["mode"] == "spy_work":
        start = int(r.get("task_started_day") or 0)
        if d > start and (d - start) % 7 == 0 and d < due:
            if watch_court(conn, st, r, d):
                return
        if due and d >= due:
            _resolve_spy(conn, st, r, d)
        return
    if r["mode"] in ("letters_home", "silent") and d >= int(r.get("next_letter_day") or 0):
        _refresh_mode(conn, r)
        gap = _letter_gap(conn, r, d)
        r["next_letter_day"] = d + gap
        if r["mode"] == "letters_home":
            from db import kin
            r["recipient"] = _family_recipient(conn, _kg(conn), r["cid"], r["home_ruler"])
            _write_home(conn, st, r, d, ctx)


def _npc_month(conn, st, d, ctx):
    """Monthly NPC parity: an NPC ruler sets an at-ease kin a task, or asks a
    disloyal one in a rival / the player's court to spy (the same door, the
    same willingness)."""
    dp = _dp()
    om = _om()
    pid = dp.player_id(conn)
    mk = om._month_key(d)
    for cid, r in sorted(_kin_state(st)["recs"].items()):
        by = r.get("home_ruler")
        if not by or by == pid or r["mode"] != "letters_home" or r.get("task_pending") \
                or r.get("held_war"):
            continue
        rival = r["host_ruler"] == pid or om.rel(conn, by, r["host_ruler"], "opinion") < -10
        if rival and h01(f"kin_npc_spy|{cid}|{mk}") < NPC_SPY_P:
            _order(conn, st, r, by, "spy_work", "spy_plots" if h01(f"kin_npc_sp2|{cid}|{mk}") < 0.4
                   else "spy_watch", "", {}, d)
        elif h01(f"kin_npc_task|{cid}|{mk}") < NPC_TASK_P:
            pick = _guard("npc task", dp._npc_pick_task, conn, st, r, d, ctx)
            if pick:
                _order(conn, st, r, by, "envoy_task", pick[0], pick[1], pick[2], d)


def daily_step(conn, day_ord):
    """EVERY day crossed (monotonic cursor), on the one diplomacy state, saved
    once at the end. -> number of records."""
    dp = _dp()
    day_ord = int(day_ord)
    st = dp.load_state(conn)
    ka = _kin_state(st)
    meta = ka["meta"]
    cur = int(meta.get("cursor") or 0)
    if cur >= day_ord:
        return len(ka["recs"])
    if cur == 0:
        cur = day_ord - 1
    # the roll call is taken on the day it would be taken (catch-up equivalence: a marriage
    # found on day d is stamped d, not the last day of the jump)
    refresh(conn, st, cur + 1)
    recs = ka["recs"]
    dead, held = _prime(conn, st)
    for cid in sorted(dead):
        _drop(conn, recs, cid, cur + 1)
    pid = dp.player_id(conn)
    ctx = {"g": None, "ws": None, "pid": pid, "alive": set(), "checked": set()}
    om = _om()
    for d in range(cur + 1, day_ord + 1):
        if d > cur + 1:
            _seen = int(meta.get("disc_day") or 0)
            refresh(conn, st, d)
            if int(meta.get("disc_day") or 0) != _seen:      # new roll call: read who lives, who is held
                dead, held = _prime(conn, st)
                for cid in sorted(dead):
                    _drop(conn, recs, cid, d)
        mk = om._month_key(d)
        if int(meta.get("month") or 0) < mk:
            first = not meta.get("month")
            meta["month"] = mk
            if not first:
                _npc_month(conn, st, d, ctx)
        for cid in sorted(recs):
            r = recs[cid]
            if cid in held:
                continue
            if r.get("held_war") or (r.get("caught_day") and not r.get("freed")):
                # no longer a prisoner (released, ransomed, peace): back to her letters
                r.update({"held_war": "", "freed": True, "mode": "letters_home"})
            _day(conn, st, r, d, ctx)
            if r.get("held_war") or (r.get("caught_day") and not r.get("freed")):
                held.add(cid)
        # a war that began (or a side joined) since: weigh the unweighed
        if d % 7 == 0:
            _guard("war weigh", _weigh_war, conn, st, om._graph(conn), d)
    meta["cursor"] = day_ord
    dp.save_state(conn, st)
    return len(recs)


def offers_monthly(conn, day_ord):
    """Once a month (the tick calls it): NPC rulers offer their vacant posts
    through the same door the player's offer takes (offers.npc_offer_posts_step).
    The month cursor lives with the kin store (one place, monotonic)."""
    dp = _dp()
    om = _om()
    st = dp.load_state(conn)
    meta = _kin_state(st)["meta"]
    mk = om._month_key(int(day_ord))
    if int(meta.get("offers_month") or 0) >= mk:
        return 0
    meta["offers_month"] = mk
    dp.save_state(conn, st)
    # The first month runs too (bugs-1121b A, user 11-21): the 7-12 s it cost Day 1's first act
    # (bug 20261120-220803/220837) is gone now the day passes run off the click.
    from db import offers
    return offers.npc_offer_posts_step(conn, int(day_ord)) or 0


# ------------------------------------------------------------------- the view

def _relation_word(kg, by, kin_cid, gender):
    fem = (gender or "").lower().startswith("f")
    if kin_cid in kg.pc.get(by, ()) or kin_cid in kg.cp.get(by, ()):
        return "daughter" if fem else "son"
    if kin_cid in kg.pp.get(by, ()) or kin_cid in kg.cc.get(by, ()):
        return "mother" if fem else "father"
    from db import kin
    if kin_cid in kin.g_siblings(kg, by):
        return "sister" if fem else "brother"
    if kin_cid in kg.mar.get(by, ()):
        return "wife" if fem else "husband"
    return "kinswoman" if fem else "kinsman"


def kin_abroad_list(conn, by_cid, day_ord=None):
    """What 'Your people there' needs: {"abroad": [...his kin at other courts],
    "in_my_court": [...other houses' kin in his], "tasks": [...], "spy_tasks":
    [...]}. Each entry: cid, name, kind, relation, court / host, recipient,
    mode (letters_home|envoy_task|spy_work|silent), task + label, due_day,
    awaiting_continue, held, diplomacy_word / intrigue_word (what HE knows of
    her; '' when he does not)."""
    from db import kin
    dp = _dp()
    day = dp._today(conn) if day_ord is None else int(day_ord)
    st = dp.load_state(conn)
    recs = _kin_state(st)["recs"]
    kg = _kg(conn)
    ids = sorted(c for c, r in recs.items() if by_cid in (r["home_ruler"], r["host_ruler"]))
    genders = {c: g for c, g in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.gender", {"ids": ids})} if ids else {}
    out = {"abroad": [], "in_my_court": [], "day": day}
    for cid in ids:
        r = recs[cid]
        home = r["home_ruler"] == by_cid
        heard = (not home) or dp.report_heard(conn, r.get("report_id"), st)
        caught_hidden = bool(r.get("caught_day")) and not heard
        e = {"cid": cid, "name": _name(conn, cid), "kind": r["kind"],
             "relation": _relation_word(kg, by_cid, cid, genders.get(cid)) if home
             else "of the house of " + (_name(conn, r["home_ruler"]) or "another"),
             "court_ruler": r["host_ruler"] if home else by_cid,
             "court_ruler_name": _name(conn, r["host_ruler"]) if home else "",
             "court_tid": r.get("host_top") or "",
             "court_name": dp._title_name(conn, r.get("host_top") or "") if home else "",
             "home_ruler": r["home_ruler"], "host_ruler": r["host_ruler"],
             "recipient": r.get("recipient") or r["home_ruler"],
             "mode": "letters_home" if caught_hidden else r["mode"], "task": r.get("task") or "",
             "task_label": dp.TASK_LABELS.get(r.get("task") or "", r.get("task") or ""),
             "task_target": r.get("task_target") or "",
             "due_day": int(r.get("task_due_day") or 0),
             "pending_task": (r.get("task_pending") or {}).get("task") or "",
             "awaiting_continue": bool(r.get("awaiting_continue")) and heard,
             "last_outcome": (r.get("last_outcome") or "") if heard else "",
             "held": bool(r.get("held_war")) and not caught_hidden, "ruling_consort": r.get("spouse") == r["host_ruler"]}
        if home and by_cid == dp.player_id(conn):
            e["diplomacy_word"] = _band_word(conn, by_cid, cid, "diplomacy")
            e["intrigue_word"] = _band_word(conn, by_cid, cid, "intrigue")
        out["abroad" if home else "in_my_court"].append(e)
    out["tasks"] = [{"key": k, "label": dp.TASK_LABELS[k], "days": dp.TASK_DAYS[k]}
                    for k in dp.ENVOY_TASKS]
    out["spy_tasks"] = [{"key": "spy_watch", "label": "Watch that court", "days": SPY_DAYS},
                        {"key": "spy_plots", "label": "Listen for plots", "days": SPY_DAYS}]
    return out
