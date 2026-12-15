"""
finance_sweep — the ONE integration of the Finances II modules into the
finance engine's sweep (plan: plans/finances-2-money-means-something.md).

Doctrine (D0): the modules never touch the sweep; this file calls them, in a
fixed order, with one shared ctx, and hands finance_engine three things —
adders for the render, the charges for the waterfall, and the statements for
the month's one batch. Nothing here calls purse.pay, deeds.record, mint_case or
create_letter inside the month; the consumers run in `after_commit` and the
daily pass, from flags. Every module is optional: a missing one (not built
yet, or cut) is a no-op, so the sweep never breaks on a half-landed epic.

The waterfall: tribute (already netted in the render) → debt → household wages
and board → retinue → works → drill → repairs → alms. The first short step takes
what is left, the rest take nothing and keep their own consequence; the treasury
floors at 0 (finance_engine's solvency clamp still stands behind this).
"""
import json
import datetime
import importlib

from db import finance_model as fm

WATERFALL = ("debt", "household", "retinue", "missions", "works", "drill", "repairs", "alms")
ARREARS_STEPS = ("household", "retinue")   # unpaid men: the month stands in arrears
TIDINGS_KEEP = 6
_TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}

_mods = {}


def _mod(name):
    """A module by name, None when it is not there. Cached per process."""
    if name not in _mods:
        try:
            _mods[name] = importlib.import_module(f"db.{name}")
        except ImportError:
            _mods[name] = None
    return _mods[name]


def push_tiding(state, text):
    """finance_state.tidings: fixed narration, newest last, capped."""
    if not text:
        return
    tid = state.setdefault("tidings", [])
    tid.append(str(text))
    del tid[:-TIDINGS_KEEP]


def _blob(drow):
    try:
        return json.loads(drow.get("blob") or "{}") or {}
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Step 1 helpers: what the render reads before it is struck
# ---------------------------------------------------------------------------

def render_adders(conn, blob, villages, county_id):
    """Pence added to the county's base render by its built works."""
    w = _mod("finance_works")
    if not w or not blob:
        return 0
    try:
        rich = w.mine_richness_of(conn, county_id)
        return int(w.render_adders(blob, int(villages or 0), rich).get("base_add", 0))
    except Exception as exc:
        print(f"[finance] works adders skipped ({county_id}): {exc}")
        return 0


def render_adders_split(conn, blob, villages, county_id):
    """(base_add, mine_add): what the county's built works add to its base render, and the share of
    it that is the precious-metal mine's (finance_works.render_adders' `mine_works` term, alone). The
    mine's share is the one part of a render that is NOT the commons' coin (review-fix B1, 10-25): it
    is struck from the seam, a named source, while every other works adder only raises what the folk
    owe. One richness read for both."""
    w = _mod("finance_works")
    if not w or not blob:
        return 0, 0
    try:
        rich = w.mine_richness_of(conn, county_id)
        base_add = int(w.render_adders(blob, int(villages or 0), rich).get("base_add", 0))
        built = (w.works_of(blob).get("built") or {})
        mine_add = 0
        if "mine_works" in built:
            only = {"works": {"built": {"mine_works": built["mine_works"]}}}
            mine_add = int(w.render_adders(only, int(villages or 0), rich).get("base_add", 0))
        return base_add, max(0, min(base_add, mine_add))
    except Exception as exc:
        print(f"[finance] works adders skipped ({county_id}): {exc}")
        return 0, 0


def drain(state, tid, county_id, blob, coin, d_ord, ride=False):
    """Unrest, banditry and graft take from the coin render — together never
    more than half (the combined floor). Returns (coin_after, info).

    ride=True: this county's render RIDES to the keep in its reeves' hands this month
    (db/render_ride.py). The roads' cut and the graft cut are then real events on that ride
    (a robbery, a reeve's skim) and are NOT taken here as well: only the unrest stays."""
    pol, roads, graft = _mod("finance_policy"), _mod("finance_roads"), _mod("graft")
    unrest = int((state.get("unrest") or {}).get(tid, 0))
    um = pol.county_unrest_mult(state, county_id, unrest, d_ord) if pol else 1.0
    bm = roads.banditry_mult(roads.banditry_of(blob)) if (roads and blob and not ride) else 1.0
    gm = graft.graft_mult(blob) if (graft and blob and not ride) else 1.0
    mult = pol.combined_drain(um, bm, gm) if pol else max(0.5, um * bm * gm)
    after = int(round(int(coin) * mult))
    return after, {"mult": mult, "lost": int(coin) - after,
                   "unrest_mult": um, "banditry_mult": bm, "graft_mult": gm}


def gage_of(state, county_id):
    """The creditor who holds this county's coin render, or None."""
    loans = _mod("finance_loans")
    if not loans or not hasattr(loans, "gage_redirect"):
        return None
    try:
        return loans.gage_redirect(state, county_id)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# The month's module steps
# ---------------------------------------------------------------------------

def _top_of(held):
    return max(held, key=lambda t: (_TIER_ORDER.get(t["tier"], 0), t["id"]))


def build_ctx(conn, fe, state, t, d, d_ord, today_ord, county_ids, county_blobs,
              coin_render, mil_strength, held, econ=None):
    top = _top_of(held) if held else t
    snap = (state.get("steward") or {}).get(t["id"]) or (state.get("steward") or {}).get(top["id"])
    return {
        "day_ord": d_ord, "date": d, "year": d.year, "month": d.month,
        "week": d_ord // 7, "today_ord": today_ord,
        "is_player": bool(t.get("is_player")),
        "fort_id": t.get("_seat") or "",
        "county_ids": list(county_ids),
        "county_blobs": county_blobs,          # the ONE shared dict (roads/works mutate it)
        "county_titles": {c: t["id"] for c in county_ids},
        "coin_render": {c: int(coin_render.get(c, 0)) for c in county_ids},
        "treasury_start": int(t.get("gold", 0)),
        "expenses_est": int((state.get("expenses_est") or {}).get(top["id"], 0)),
        "steward": snap, "marshal": (state.get("marshal") or {}).get(top["id"]),
        "h01": fe.h01, "military_strength": int(mil_strength or 0),
        "top_title_id": top["id"], "holder_cid": t.get("holder") or "",
        "econ": econ,
    }


def _people_month(conn, state, title_list, d, d_ord, econ=None):
    """Military options, once a month for the whole world: the people drift
    toward the lords' targets and grow (manpower.month_step — idempotent on
    the month key); food bands drive growth, migration, and unrest via
    econ_step.month_people; and a lord who holds half of a duchy or kingdom
    finds he has a de jure claim on it (titles). Runs before the per-title
    modules so this month's render reads this month's people."""
    month_key = f"{d.year:04d}-{d.month:02d}"
    tidings = state.setdefault("tidings", [])
    try:
        from db import manpower
        mst = manpower.load_state(conn)
        manpower.ensure_all(conn, mst)
        res = manpower.month_step(conn, mst, d_ord, month_key) or {}
        if econ is not None:
            from db import econ_step
            mp_res = econ_step.month_people(conn, econ, mst, state, d) or {}
            for line in mp_res.get("tidings") or []:
                tidings.append(line)
            try:
                # CONVERSION V1: faith unrest and the flight of the old faith's believers under an
                # Enforced county (after the famine flight, whose headcount it is capped against)
                from db import faith_policy
                faith_policy.month_effects(conn, econ, mst, state, d, mp_res)
            except Exception as exc:
                print(f"[finance] faith policy month skipped: {exc}")
            try:
                # CONVERSION V4b: an atheist ruler's seizure of church lands (O3, NPC rule) and the
                # proselytisers' off-screen conversions (C4) - their own month key in the finance state
                from db import faith_spread
                faith_spread.month_step(conn, econ, state, d)
            except Exception as exc:
                print(f"[finance] faith spread month skipped: {exc}")
            try:
                # TOWN GROWTH AND DECAY (town-layout B6): every v2 place's houses fill, empty, fall or burn
                # by the people this month left it and the county's means (own month key in the finance
                # state; a v1 place is never touched)
                from db import town_growth
                town_growth.month_step(conn, econ, mst, state, d)
            except Exception as exc:
                print(f"[finance] town growth month skipped: {exc}")
        manpower.save_state(conn, mst)
        for line in res.get("tidings") or []:
            tidings.append(line)
    except Exception as exc:
        print(f"[finance] people month skipped: {exc}")
    try:
        from db import titles
        lords = sorted({t["holder"] for t in title_list
                        if t.get("is_player") and t.get("holder")})
        for pid in lords:
            for line in titles.check_de_jure_claims(conn, pid, d_ord) or []:
                tidings.append(line)
    except Exception as exc:
        print(f"[finance] de jure claims skipped: {exc}")
    del tidings[:-6]


def month_modules(conn, fe, state, title_list, render_of, county_blobs, d, d_ord,
                  today_ord, mil_by_tid, econ=None):
    """Run every module's month_step with one ctx per title. Returns
    {tid: {"ctx": ctx, "outs": {name: out}}} — only for player titles (NPC
    realms are bulk deltas; the skim is the one module that also runs for an
    NPC title, since a dishonest steward robs any lord)."""
    by_holder = {}
    for t in title_list:
        if t.get("holder"):
            by_holder.setdefault(t["holder"], []).append(t)
    _people_month(conn, state, title_list, d, d_ord, econ=econ)
    out = {}
    for t in title_list:
        r = render_of.get(t["id"])
        county_ids = [r["county"]] if r and r.get("county") else []
        coin_render = {r["county"]: r["coin"]} if county_ids else {}
        held = by_holder.get(t.get("holder") or "", [t])
        ctx = build_ctx(conn, fe, state, t, d, d_ord, today_ord, county_ids,
                        county_blobs, coin_render, mil_by_tid.get(t["id"], 0), held,
                        econ=econ)
        # What the steward can skim is what REACHED the title: the render net of the tribute
        # and the gage (fix2 E1: a steward can only steal coin that is there). It is this
        # title's own county, kept in its own key: `coin_render` is rewritten with every held
        # county for the top title below, and the roads/policy modules want the gross.
        if county_ids and r:
            ctx["audit_render"] = {r["county"]: max(0, int(r["coin"]) - int(r.get("tribute") or 0)
                                                    - int(r.get("gaged_d") or 0))}
        else:
            ctx["audit_render"] = {}     # no county of its own: no render reached it, nothing to skim twice
        t["holder_cid"] = t.get("holder") or ""
        outs = {}
        if t.get("is_player"):
            top = _top_of(held)
            is_top = top["id"] == t["id"]
            # Household-wide steps run on the holder's top title with every
            # held county's coin in view; county steps run on each Count title.
            if is_top:
                all_counties = [render_of[h["id"]]["county"] for h in held
                                if render_of.get(h["id"]) and render_of[h["id"]].get("county")]
                ctx_top = dict(ctx, county_ids=all_counties,
                               coin_render={c: render_of[h["id"]]["coin"] for h in held
                                            for c in [render_of.get(h["id"], {}).get("county")] if c},
                               county_titles={render_of[h["id"]]["county"]: h["id"] for h in held
                                              if render_of.get(h["id"], {}).get("county")})
                ctx = ctx_top
                for name in ("finance_policy", "finance_military", "finance_loans",
                             "officer_missions"):
                    m = _mod(name)
                    if m and hasattr(m, "month_step"):
                        try:
                            outs[name] = m.month_step(conn, state, t, ctx)
                        except Exception as exc:
                            print(f"[finance] {name}.month_step skipped ({t['id']}): {exc}")
            if county_ids:
                for name in ("finance_works", "finance_roads"):
                    m = _mod(name)
                    if m and hasattr(m, "month_step"):
                        try:
                            outs[name] = m.month_step(conn, state, t, ctx)
                        except Exception as exc:
                            print(f"[finance] {name}.month_step skipped ({t['id']}): {exc}")
        if county_ids:
            m = _mod("finance_audit")
            if m:
                try:
                    outs["finance_audit"] = m.month_step(conn, state, t, ctx)
                except Exception as exc:
                    print(f"[finance] finance_audit.month_step skipped ({t['id']}): {exc}")
        if county_ids and not t.get("is_player"):
            # Macro-economy M0 + OI-2283: riot/flight runs realm-wide; theft-at-70
            # queues into unrest_crime_q for capped AI courts (npc_moots tries them).
            m = _mod("finance_policy")
            if m and hasattr(m, "unrest_flags"):
                try:
                    teeth = m.unrest_flags(state, t["id"], ctx) or {}
                    if teeth.get("unrest_crime"):
                        from db import ai_courts
                        capped = set(ai_courts.capped_ai_courts(conn))
                        q = state.setdefault("unrest_crime_q", {})
                        mk = m._month_key(ctx)
                        for co in teeth["unrest_crime"]:
                            if co in capped:
                                q[co] = mk
                except Exception as exc:
                    print(f"[finance] NPC unrest flags skipped ({t['id']}): {exc}")
        out[t["id"]] = {"ctx": ctx, "outs": outs}
    return out


def charges_of(outs, wages, lights, board_mult, lighting_mult):
    """The ordered charges a player title WANTS this month, by waterfall step:
    [(step, label, pence)]. Household wages and lights are the engine's; the
    rest come from the modules' lines (each line carries its step)."""
    charges = []
    loans = outs.get("finance_loans") or {}
    for l in loans.get("lines") or []:
        if int(l.get("amount", 0)) < 0:
            charges.append(("debt", l["label"], -int(l["amount"]), l))
    if wages:
        w = int(round(wages * board_mult))
        charges.append(("household", None, w, None))
    if lights:
        charges.append(("household", "lights", int(round(lights * lighting_mult)), None))
    for name, step_default in (("finance_military", "retinue"), ("finance_works", "repairs"),
                               ("finance_policy", "alms"), ("officer_missions", "missions")):
        o = outs.get(name) or {}
        for l in o.get("lines") or []:
            if int(l.get("amount", 0)) < 0:
                charges.append((l.get("step") or step_default, l["label"],
                                -int(l["amount"]), l))
    order = {s: i for i, s in enumerate(WATERFALL)}
    charges.sort(key=lambda c: order.get(c[0], 99))
    return charges


def waterfall(available, charges):
    """Pay the charges in order from `available`. Returns (paid_total,
    paid_by_step, short_steps) — a short step takes what is left."""
    left = max(0, int(available))
    paid_by, short = {}, []
    total = 0
    for step, _label, pence, _l in charges:
        pence = max(0, int(pence))
        pay = min(left, pence)
        if pay < pence:
            short.append(step)
        left -= pay
        total += pay
        paid_by[step] = paid_by.get(step, 0) + pay
    return total, paid_by, short


# ---------------------------------------------------------------------------
# After the commit — the consumers
# ---------------------------------------------------------------------------

def _steward_starts(conn, state, works, t, wg, d_ord, econ=None):
    """works_auto == "pick": the steward starts his own pick. Runs after the
    month's commit (never inside a transaction). Returns True when the work
    opened (tiding pushed, decision logged in the IN-MEMORY state, which the
    caller saves); on any failure prints why and returns False so the pick
    stays the standing ask."""
    args = wg.get("args") or {}
    try:
        # the month's in-memory econ (works' material wants land in it, not in
        # a copy the daily pass would overwrite); None = start_work loads its own
        res = works.start_work(conn, t["holder"], args["title_id"],
                               args["county_id"], args["key"], econ_st=econ,
                               place_id=args.get("place_id") or None,
                               paid_by=args.get("paid_by") or "lord")
        if not res.get("ok"):
            print(f"[finance] steward's own start skipped ({t['id']}): "
                  f"{res.get('reason')}")
            return False
    except Exception as exc:
        print(f"[finance] steward's own start skipped ({t['id']}): {exc}")
        return False
    try:
        name = works.WORKS[args["key"]]["name"]
        county = works._county_name(conn, args["county_id"])
        what = f"the {name} in {county}"
        if args["key"] == "town_walls" and res.get("place_name"):     # P10: the town, and who pays
            from db import finance_matters as _fmat
            what = _fmat.work_phrase(dict(args, place_name=res["place_name"]), county)
        push_tiding(state, f"The steward has begun {what} on his own "
                           f"judgement, paying {fm.fmt_lsd(res.get('paid_d', 0))} "
                           f"toward the first instalment.")
    except Exception as exc:
        print(f"[finance] steward's start tiding skipped ({t['id']}): {exc}")
    log = state.setdefault("decisions", [])
    log.append({"day": int(d_ord), "title_id": t["id"], "kind": "start_work",
                "args": dict(args), "by": "steward", "ok": True})
    del log[:-24]
    return True


def _hold_clock(conn):
    """The minute an officer's new ask is held from (finance_elbow.mint_holds),
    or None - no hold - while a Span runs (nobody walks up through a Span; the
    ask goes straight to the docket) or with no clock to read."""
    try:
        from db import needs
        if needs.SPAN_SUSPEND:
            return None
        from db import span_engine
        if span_engine.is_open(conn):
            return None
        from db import drama_engine
        return int(drama_engine.now_abs(conn)) or None
    except Exception as exc:
        print(f"[finance] elbow hold clock unread (no hold): {exc}")
        return None


def after_commit(conn, fe, state, mods, title_list, d, d_ord, today_ord, econ=None):
    """Deeds, promotes, opinion nudges, piety, officer goals, tidings. Each
    guarded: a consumer that fails must not stop the next."""
    aud, pol, mil, works, roads = (_mod("finance_audit"), _mod("finance_policy"),
                                   _mod("finance_military"), _mod("finance_works"),
                                   _mod("finance_roads"))
    religion = _mod("religion")
    # One sites pass for the titles loop ONLY (not npc_sinks / merchant_purse): officer_goal and
    # _steward_starts read the worked ids / county sites per title. finance_works.start_work drops the
    # pass's "worked" cache the moment it saves a new active work. Never nested: a caller's pass stays.
    from db import sites as _sites
    _own_sites_pass = _sites._pass(conn) is None
    if _own_sites_pass:
        _sites.begin_pass(conn, state)
    try:
        for t in title_list:
            rec = mods.get(t["id"])
            if not rec:
                continue
            ctx, outs = rec["ctx"], rec["outs"]
            skim = ((outs.get("finance_audit") or {}).get("flags") or {}).get("skim")
            if skim and aud:
                try:
                    county = (ctx.get("county_ids") or [""])[0]
                    aud.record_skim_deed(conn, state, t["id"], skim, d_ord,
                                         t.get("holder") or "", ctx.get("fort_id") or "", county,
                                         is_player=bool(t.get("is_player")))
                except Exception as exc:
                    print(f"[finance] skim deed skipped ({t['id']}): {exc}")
            for o in outs.values():
                for line in (o or {}).get("tidings") or []:
                    push_tiding(state, line)
            if not t.get("is_player"):
                continue
            pflags = ((outs.get("finance_policy") or {}).get("flags") or {})
            if pol and "finance_policy" in outs:
                try:
                    pol.apply_flags(state, t, ctx, pflags)
                    pol.promote(state, t["id"])
                except Exception as exc:
                    print(f"[finance] policy promote skipped: {exc}")
                for cid, delta in pflags.get("opinion_nudges") or []:
                    if cid and t.get("holder"):
                        fe._bump_opinion(conn, cid, t["holder"], int(delta))
                for cid, n in pflags.get("piety") or []:
                    if religion and cid:
                        try:
                            religion.grant_piety(conn, cid, int(n), reason="alms")
                        except Exception as exc:
                            print(f"[finance] piety skipped: {exc}")
                if pflags.get("riot"):
                    state.setdefault("matters", {})[t["id"]] = {
                        "kind": "riot", "args": {"county_id": pflags["riot"][0]}, "day": d_ord}
            if mil and "finance_military" in outs:
                try:
                    mil.promote(state, t["id"])
                except Exception as exc:
                    print(f"[finance] military promote skipped: {exc}")
            # The officers' standing asks — the future skip screen reads these too.
            goals = {}
            _ow_live = False
            try:
                wg = works.officer_goal(state, t, ctx, conn) if (works and ctx.get("county_ids")) else None
                # crime-flow W1: while the steward's Day-1 works proposal stands
                # (db/opening_works.py) he asks for no second work, nor starts one
                _ow_live = _opening_works_live(conn, t, ctx, today_ord, d_ord=d_ord)
                if _ow_live:
                    wg = None
                # The envelopes are the household's: only its top title (the one
                # finance_policy ran on) may start, once a month. And ctx's
                # treasury_start is the chest BEFORE this account, so the steward
                # picks again against the chest as the account left it — never
                # into the three months' reserve.
                if (wg and pol and "finance_policy" in outs
                        and pol.policy_of(state, t["id"]).get("works_auto") == "pick"):
                    live = works.officer_goal(state, t, dict(ctx, treasury_start=works._gold_of(conn, t["id"])), conn)
                    if live and _steward_starts(conn, state, works, t, live, d_ord, econ=econ):
                        wg = None          # done, not asked
                if pol:
                    goal_ctx = dict(ctx)
                    if works and conn is not None:
                        goal_ctx["treasury_start"] = works._gold_of(conn, t["id"])
                    for g in pol.officer_goals(state, t, goal_ctx, wg) or []:
                        goals.setdefault(g.get("officer", "steward"), g)
                if roads and ctx.get("county_ids") and "marshal" not in goals:
                    ask = roads.standing_ask(state, t, ctx)
                    if ask:
                        goals["marshal"] = dict(ask, officer="marshal")
            except Exception as exc:
                print(f"[finance] officer goals skipped ({t['id']}): {exc}")
            if _ow_live and (goals.get("steward") or {}).get("kind") in ("start_work", "build_walls"):
                goals.pop("steward", None)
            old_goals = (state.get("officer_goals") or {}).get(t["id"])
            state.setdefault("officer_goals", {})[t["id"]] = goals
            # A NEW ask is raised in person first (bug inbox 10-31): the officer
            # walks up with it (finance_elbow) and it is withheld from the docket
            # until he has, or six game hours pass.
            if goals or old_goals:
                try:
                    from db import finance_elbow as _elb
                    _elb.mint_holds(conn, state, t["id"], old_goals, goals,
                                    _hold_clock(conn), t.get("holder") or None)
                except Exception as exc:
                    print(f"[finance] elbow holds skipped ({t['id']}): {exc}")
    finally:
        if _own_sites_pass:
            _sites.end_pass(conn)
    # scarcity P4 (v2.6 / v2.10): the NPC rulers' feasts and endowments, and the lord's
    # wedding notices, once a month (db/npc_sinks.py; the chests are committed by now,
    # so every coin moves through purse.transfer; econ is saved by the month's step 4d)
    try:
        from db import npc_sinks
        npc_sinks.month(conn, fe, state, title_list, d, d_ord, econ_st=econ)
    except Exception as exc:
        print(f"[finance] NPC sinks skipped: {exc}")
    # scarcity tuning 2: the traders spend their excess - household out of the map, dues to the lord
    try:
        from db import merchant_purse
        merchant_purse.month_step(conn, state, d_ord, f"{d.year:04d}-{d.month:02d}", econ_st=econ)
    except Exception as exc:
        print(f"[finance] traders' spending skipped: {exc}")


# ---------------------------------------------------------------------------
# The weekly and daily passes (called from finance_engine.daily_pass)
# ---------------------------------------------------------------------------

def _county_steward_map(fe, state, titles, demesne):
    """{county_id: effective steward skill} for every county with a Count title (economy round 2,
    R2). The skill is the monthly snapshot state["steward"][title]["stw"] of the holder's top
    title (else the county title's own), through finance_policy.focus_steward_stat; 0 without one."""
    pol = _mod("finance_policy")
    top_of_holder = {}
    for tid, t in titles.items():
        h = t.get("holder")
        if not h:
            continue
        k = (fe._TIER_ORDER.get(t.get("tier"), 0), tid)
        if h not in top_of_holder or k > top_of_holder[h][0]:
            top_of_holder[h] = (k, tid)
    snaps = state.get("steward") or {}
    out = {}
    for tid, t in sorted(titles.items()):
        cid = (demesne.get(tid) or {}).get("county")
        if not cid or t.get("tier") != "Count":
            continue
        top_tid = (top_of_holder.get(t.get("holder")) or (None, tid))[1]
        use_tid = tid if snaps.get(tid) else top_tid
        snap = snaps.get(use_tid) or {}
        try:
            # an empty seat is snapshotted at 6 with no man (finance_engine ~705): no steward = 0
            stw = int(snap.get("stw") or 0) if snap.get("cid") else 0
        except Exception:
            stw = 0
        # E2: the trade FOCUS binds on the household's TOP title (finance_engine ~1241), so ask it there
        # when it has a policy, else on the county title.
        foc_tid = top_tid if (state.get("policy") or {}).get(top_tid) else use_tid
        out[cid] = int(pol.focus_steward_stat(state, foc_tid, stw)) if (pol and stw > 0) else max(0, stw)
    return out


def weekly(conn, fe, state, d, d_ord, econ=None, master_status=None):
    """The working beat: works progress, banditry drifts, a train sets out.
    Blob writes are the modules' own, each guarded by its cursor."""
    titles, lieges, demesne = fe._bulk_world(conn)
    county_blobs = {}
    for tid, drow in demesne.items():
        if drow.get("county"):
            county_blobs[drow["county"]] = _blob(drow)
    works, roads, pol, trains = (_mod("finance_works"), _mod("finance_roads"),
                                 _mod("finance_policy"), _mod("merchant_travel"))
    graft = _mod("graft")
    graft_coin, graft_median = {}, 0
    if graft:
        # M3 throughput: an estimate of each county's monthly coin render (the
        # customary rate, a mid steward, this month's harvest) against the world median
        for tid, drow in demesne.items():
            if drow.get("county"):
                try:
                    graft_coin[tid] = int(fe._render_month(
                        tid, drow, d.year, d.month, "customary", 10)[1])
                except Exception:
                    pass
        vals = sorted(graft_coin.values())
        graft_median = vals[len(vals) // 2] if vals else 0
    if econ is not None:
        # Economy round 2 (R2): the weekly county -> effective steward skill map, read by
        # econ_step.week_step (rot) and by merchant_travel / cogs / works as
        # econ.get("stw", {}).get(county_id, 0). Each Count's lord's TOP title's steward snapshot
        # (a duke's seat and his vassals' counties each use their OWN lord's steward), through
        # focus_steward_stat (the 'trade' focus halves it). 0 = no steward / no snapshot = neutral
        # (never graft.NO_STEWARD, which is a laxity penalty, not a skill).
        try:
            econ["stw"] = _county_steward_map(fe, state, titles, demesne)
        except Exception as exc:
            econ["stw"] = {}
            print(f"[finance] steward map skipped: {exc}")
    if econ is not None:
        try:
            from db import econ_step, manpower as _mp
            mst = _mp.load_state(conn)
            if not mst.get("counties"):
                _mp.ensure_all(conn, mst)
            econ_step.bind_masters(conn, econ, status=master_status)
            try:
                from db import endeavours as _end_wk
                _end_wk.weekly_offscreen_pass(conn, state, econ, d_ord, _end_wk.week_of(d_ord))
            except Exception as exc:
                print(f"[finance] endeavours weekly_offscreen_pass skipped: {exc}")
            w_out = econ_step.week_step(conn, econ, mst["counties"], d_ord, d, fin_state=state) or {}
            for line in w_out.get("tidings") or []:
                push_tiding(state, line)
            # Succession news (a works stood cold, a new master came) is
            # queued on the econ state by the daily roll call; the week tells it.
            for line in econ.pop("tidings", None) or []:
                push_tiding(state, line)
        except Exception as exc:
            print(f"[finance] econ week_step skipped: {exc}")
        # Scarcity v2.3: the peddlers walk the county borders right after the week's stores
        # and prices (db/peddlers.py: one lot a county a week of the basics, no coin).
        try:
            from db import peddlers
            peddlers.weekly(conn, econ, state, d_ord)
        except Exception as exc:
            print(f"[finance] peddlers skipped: {exc}")
    else:
        try:
            from db import endeavours as _end_wk
            _end_wk.weekly_offscreen_pass(conn, state, None, d_ord, _end_wk.week_of(d_ord))
        except Exception as exc:
            print(f"[finance] endeavours weekly_offscreen_pass skipped: {exc}")
    # each holder's TOP title (the engine's tier-then-id rule): the NPC debt
    # store is keyed there (the pooled purse), so graft reads a duke's
    # bankruptcy from his duchy, not from each county
    top_of_holder = {}
    for _tid, _t in titles.items():
        _h = _t.get("holder")
        if not _h:
            continue
        _k = (fe._TIER_ORDER.get(_t.get("tier"), 0), _tid)
        if _h not in top_of_holder or _k > top_of_holder[_h][0]:
            top_of_holder[_h] = (_k, _tid)
    # tuning round 2: the median pooled treasury of count-tier rulers (graft's hoard term)
    _hoards = sorted(int((titles.get(v[1]) or {}).get("gold") or 0)
                     for v in top_of_holder.values()
                     if (titles.get(v[1]) or {}).get("tier") == "Count")
    hoard_median = _hoards[len(_hoards) // 2] if _hoards else 0
    for tid in sorted(titles):
        t = titles[tid]
        drow = demesne.get(tid)
        if not drow or not drow.get("county"):
            continue
        county_ids = [drow["county"]]
        ctx = build_ctx(conn, fe, state, t, d, d_ord, d_ord, county_ids, county_blobs,
                        {}, t.get("military_strength", 0), [t], econ=econ)
        ctx["graft_coin"], ctx["graft_median"] = graft_coin.get(tid, 0), graft_median
        ctx["top_tid"] = (top_of_holder.get(t.get("holder")) or (None, tid))[1]
        ctx["graft_hoard"] = int((titles.get(ctx["top_tid"]) or {}).get("gold") or 0)
        ctx["hoard_median"] = hoard_median
        if works and not t.get("is_player"):
            cid_npc = drow["county"]
            if works.works_of(county_blobs.get(cid_npc)).get("active"):
                try:
                    works.release_orphaned_work(conn, cid_npc, county_blobs.get(cid_npc), econ, d_ord)
                except Exception as exc:
                    print(f"[finance] orphaned NPC work cleanup skipped ({cid_npc}): {exc}")
        for name, m, player_only in (("finance_works", works, True),
                                     ("graft", graft, False),
                                     ("finance_roads", roads, False),
                                     ("finance_policy", pol, True)):
            if not m or not hasattr(m, "week_step"):
                continue
            if player_only and not t.get("is_player"):
                continue
            try:
                out = m.week_step(conn, state, t, ctx)
            except Exception as exc:
                print(f"[finance] {name}.week_step skipped ({tid}): {exc}")
                continue
            for line in (out or {}).get("tidings") or []:
                if t.get("is_player"):
                    push_tiding(state, line)
            built = ((out or {}).get("flags") or {}).get("works_built") or []
            mil = _mod("finance_military")
            for county, key in built:
                if key == "walls" and mil:
                    mil.add_walls(state, tid, t.get("tier") or "Count")
    if pol and hasattr(pol, "week_focus"):
        by_holder = {}
        for tid in sorted(titles):
            t = titles[tid]
            if t.get("holder"):
                by_holder.setdefault(t["holder"], []).append(t)
        for holder in sorted(by_holder):
            held = by_holder[holder]
            top = _top_of(held)
            drow = demesne.get(top["id"])
            if drow and drow.get("county"):
                top_counties = [drow["county"]]
            else:
                top_counties = [demesne[h["id"]]["county"] for h in held
                                if demesne.get(h["id"]) and demesne[h["id"]].get("county")]
            top_ctx = build_ctx(conn, fe, state, top, d, d_ord, d_ord, top_counties,
                                county_blobs, {}, top.get("military_strength", 0),
                                held, econ=econ)
            try:
                f_out = pol.week_focus(conn, state, top, top_ctx)
            except Exception as exc:
                print(f"[finance] finance_policy.week_focus skipped ({top['id']}): {exc}")
                continue
            for line in (f_out or {}).get("tidings") or []:
                if top.get("is_player"):
                    push_tiding(state, line)
    if econ is not None:
        # Commodities waves 2-5, after the week's stores, prices and works
        # and before the merchant trains spawn on them: the armies eat (and
        # the blockade is struck), the steward's carts and the cogs go out,
        # and the week's market crimes are dealt. Each mutates the econ dict
        # in memory only; the daily pass saves it. Coin moves through purse
        # inside each module (their gold_delta is a report, not owed here).
        # cogs and econ_war push their own tidings; carts only return theirs.
        for name, fn, args, tell in (
                ("econ_war", "hosts_eat", (conn, econ, state, d_ord), False),
                ("carts", "weekly", (conn, fe, state, d, d_ord, econ), True),
                ("cogs", "weekly", (conn, fe, state, d, d_ord, econ), False),
                ("market_crimes", "weekly", (conn, econ, state, d_ord), False)):
            m = _mod(name)
            if not m or not hasattr(m, fn):
                continue
            try:
                res = getattr(m, fn)(*args) or {}
            except Exception as exc:
                print(f"[finance] {name}.{fn} skipped: {exc}")
                continue
            if tell:
                for line in res.get("tidings") or []:
                    push_tiding(state, line)
    if trains and hasattr(trains, "spawn_weekly"):
        try:
            trains.spawn_weekly(conn, state, d_ord // 7, d_ord, econ=econ)
        except Exception as exc:
            print(f"[finance] trains.spawn_weekly skipped: {exc}")


def daily(conn, fe, state, d_ord):
    """Audits fall due, flags become deeds and cases, trains move a leg."""
    for name, fn in (("finance_audit", "resolve_audits"),
                     ("finance_audit", "ask_ahead"), ("officer_missions", "daily_step"),
                     ("summons", "daily_step"),
                     ("finance_policy", "consume_flags"),
                     ("finance_loans", "consume_flags"), ("merchant_travel", "daily_step"),
                     ("cogs", "daily_step"),
                     # scarcity v2.11: the council's monthly readings and the spymaster's finds
                     ("council_intel", "daily_step"),
                     ("matches", "daily_step")):
        m = _mod(name)
        if not m or not hasattr(m, fn):
            continue
        try:
            if fn == "resolve_audits":
                getattr(m, fn)(conn, state, d_ord, fe.h01)
            else:
                getattr(m, fn)(conn, state, d_ord)
        except Exception as exc:
            print(f"[finance] {name}.{fn} skipped: {exc}")
    # Realm Statecraft 3.2: the alliance sweep - calls of a war that ended are
    # voided, and each new month the dead pacts are pruned and the AI may
    # offer ONE alliance world-wide (monotonic month cursor in alliance_state).
    try:
        from db import alliances
        alliances.daily(conn, d_ord)
        # told the SAME day: matches.daily_step drained the word before the
        # lapses above existed (draining twice is harmless, take_word clears)
        for line in alliances.take_word(conn):
            push_tiding(state, line)
    except Exception as exc:
        print(f"[finance] alliances.daily skipped: {exc}")


# ---------------------------------------------------------------------------
# The book — one payload
# ---------------------------------------------------------------------------

def _unwithheld_goals(conn, state, tid):
    """officer_goals[tid] less the asks finance_elbow still holds back for
    their officer to raise in person (the Economy book's "What the officers ask")."""
    goals = (state.get("officer_goals") or {}).get(tid) or {}
    if not isinstance(goals, dict) or not state.get("elbow_holds"):
        return goals
    try:
        from db import drama_engine
        from db import finance_elbow
        now = int(drama_engine.now_abs(conn)) or None
        return {k: v for k, v in goals.items()
                if not finance_elbow.withheld(state, tid, k, now, v)}
    except Exception as exc:
        print(f"[finance] elbow hold filter skipped: {exc}")
        return goals


def economy_view(conn, fe, pid):
    """ledger_view plus every module's view per held title, the tidings, the
    officers' asks, the proposal queue and the decisions log."""
    base = fe.ledger_view(conn, pid)
    state = fe._load_state(conn)
    titles, lieges, demesne = fe._bulk_world(conn)
    econ_st = None
    w_d = None
    try:
        from db import econ as _econ
        econ_st = _econ.load(conn)
        _w_ord, w_d = _econ.world_date(conn)
        if _econ.ensure_seeded(conn, econ_st, today_ord=_w_ord, d=w_d):
            _econ.save(conn, econ_st)
    except Exception as exc:
        print(f"[finance] econ load for view skipped: {exc}")
    if econ_st is not None:
        # E3: the Stores tab's rot_cut_pct reads econ["stw"]; make it current (the monthly/weekly
        # pass writes it, but a view after an appointment must not show last week's skill). Not saved.
        try:
            econ_st["stw"] = _county_steward_map(fe, state, titles, demesne)
        except Exception as exc:
            print(f"[finance] steward map for view skipped: {exc}")
    all_held_counties = []
    for ht in base.get("titles") or []:
        hd = demesne.get(ht["id"]) or {}
        if hd.get("county") and hd["county"] not in all_held_counties:
            all_held_counties.append(hd["county"])
    council_tid = ""
    try:
        from db import matters as _mt0
        council_tid = _mt0.council_title_id(conn, pid)
    except Exception as exc:
        print(f"[finance] council title skipped: {exc}")
    # a judgment is owed by the man, not by a title: the Debts tab lists it once, on his highest title
    # (unified Realm Treasury: base["titles"][0] is ranked top-first by finance_engine.ranked_held_titles)
    _top_tid = (base.get("titles") or [{}])[0].get("id") or ""
    for t in base.get("titles") or []:
        tid = t["id"]
        trow = dict(titles.get(tid) or {"id": tid, "tier": t.get("tier"), "gold": t.get("treasury_d", 0)})
        trow["holder_cid"] = pid
        trow["holder"] = pid
        trow["_judgments_here"] = tid == _top_tid
        drow = demesne.get(tid) or {}
        county_blobs = {drow["county"]: _blob(drow)} if drow.get("county") else {}
        ctx = {"county_ids": list(county_blobs), "county_blobs": county_blobs,
               "expenses_est": int((state.get("expenses_est") or {}).get(tid, 0)),
               "county_titles": {c: tid for c in county_blobs},
               "econ": econ_st}
        t["county_id"] = drow.get("county") or ""
        t["expenses_est_d"] = ctx["expenses_est"]
        for name, key in (("finance_works", "works"), ("finance_policy", "policy"),
                          ("finance_audit", "audit"), ("finance_military", "arms"),
                          ("finance_roads", "roads"), ("finance_loans", "debts"),
                          ("merchant_travel", "trains")):
            m = _mod(name)
            if not m or not hasattr(m, "view"):
                continue
            try:
                try:
                    t[key] = m.view(conn, state, trow, ctx)
                except TypeError:
                    t[key] = m.view(conn, state, trow)
            except Exception as exc:
                print(f"[finance] {name}.view skipped ({tid}): {exc}")
                t[key] = None
        # An ask its officer has yet to raise in person is not in the book either.
        t["officer_goals"] = _unwithheld_goals(conn, state, tid)
        # The front of the matters agenda (the legacy state["proposal"] slot is
        # migrated away): the agenda is keyed on the ONE council title.
        t["proposal"] = None
        try:
            from db import matters as _mt
            if tid == council_tid:
                _ag = _mt.agenda(conn, tid)
                t["proposal"] = _ag[0] if _ag else None
        except Exception as exc:
            print(f"[finance] agenda front skipped ({tid}): {exc}")
        # The book's audit button needs a man to send; the Demesne tab wants
        # what the county produces.
        if isinstance(t.get("audit"), dict):
            t["audit"]["auditors"] = _auditors(conn, pid)
        trains = _mod("merchant_travel")
        if trains and drow.get("county") and isinstance(t.get("works"), dict):
            try:
                t["produce"] = trains.produce_of_county(conn, drow["county"], state)
            except Exception:
                t["produce"] = []
        t["stores"] = []
        if econ_st is not None:
            try:
                from db import econ_step as _estep
                store_cids = [drow["county"]] if drow.get("county") else list(all_held_counties)
                t["stores"] = _estep.stores_view_for_counties(conn, econ_st, store_cids, d=w_d)
            except Exception as exc:
                print(f"[finance] stores view skipped ({tid}): {exc}")
                t["stores"] = []
            # commodities waves 2-3: the lord's wains and cog (the Trade tab)
            for key, name in (("carts", "carts"), ("cogs", "cogs")):
                vm = _mod(name)
                if not vm or not hasattr(vm, "view"):
                    continue
                try:
                    t[key] = vm.view(conn, econ_st, tid)
                except Exception as exc:
                    print(f"[finance] {name} view skipped ({tid}): {exc}")
        t["renown"] = int((state.get("renown") or {}).get(tid, 0))
        # LEGACY: the number stays for the book's own thresholds (the UI never prints it);
        # the player's reading is unrest_band / unrest_trend (scarcity v2.11: band words).
        t["unrest"] = int((state.get("unrest") or {}).get(tid, 0))
        t["tax_next"] = (state.get("tax_next") or {}).get(tid)   # a pending rate
        # The steward asks first (scarcity v2.12): foreign cargoes offered for this county
        t["lifeline_offers"] = []
        try:
            from db import cogs as _cogs
            t["lifeline_offers"] = _cogs.offers_view(conn, state, tid)
        except Exception as exc:
            print(f"[finance] lifeline offers skipped ({tid}): {exc}")
    # Unified Realm Treasury: propagate the realm treasury band onto subordinate lenses so a
    # county lens never reports a false "empty" treasury band.
    _top_entry = next((x for x in base.get("titles") or [] if x.get("id") == _top_tid), None)
    _top_pol = (_top_entry or {}).get("policy") if isinstance(_top_entry, dict) else None
    if isinstance(_top_pol, dict) and _top_pol.get("band"):
        for t in base.get("titles") or []:
            if t.get("id") != _top_tid and isinstance(t.get("policy"), dict):
                t["policy"]["band"] = _top_pol["band"]
                t["policy"]["band_fact"] = _top_pol.get("band_fact") or ""
    # Your own realm through your council (scarcity v2.11): corruption from the steward,
    # banditry from the marshal, the spymaster's finds - bands and trends, sharpened by skill.
    # The roads' exact figures are rewritten to what the marshal has earned; on any failure the
    # gate CLOSES (no number leaves), never opens.
    base["intel"] = None
    try:
        from db import council_intel as _ci
        held = [(t["id"], (demesne.get(t["id"]) or {})["county"], _blob(demesne.get(t["id"]) or {}))
                for t in base.get("titles") or [] if (demesne.get(t["id"]) or {}).get("county")]
        base["intel"] = _ci.realm_view(conn, state, pid, held, _ci.today_ord(conn))
        readings = {r["county_id"]: r for r in base["intel"]["banditry"]}
        bands = {r["title_id"]: r for r in base["intel"]["unrest"]}
        for t in base.get("titles") or []:
            if isinstance(t.get("roads"), dict):
                _ci.gate_roads(t["roads"].get("counties"), readings)
            ub = bands.get(t["id"])
            t["unrest_band"] = ub["band"] if ub else _ci.unrest_band(t.get("unrest", 0))
            t["unrest_trend"] = ub["trend"] if ub else 0
            # the tallage card carried the county's number (finance_policy._tallage_status):
            # a band key here, like everywhere
            for tal in ((t.get("policy") or {}).get("tallage") or {}).values():
                if isinstance(tal, dict) and "unrest" in tal:
                    tal["unrest_band"] = _ci.unrest_band(tal.pop("unrest"))
    except Exception as exc:
        print(f"[finance] council intel skipped: {exc}")
        for t in base.get("titles") or []:
            for row in ((t.get("roads") or {}).get("counties") or []):
                row["banditry"] = row["baseline"] = row["render_mult"] = None
            for tal in ((t.get("policy") or {}).get("tallage") or {}).values():
                if isinstance(tal, dict):
                    tal.pop("unrest", None)
    base["tidings"] = list(state.get("tidings") or [])
    from db import dungeon as _dg_tid
    base["dungeon_tidings"] = _dg_tid.recent_tidings(conn)
    base["decisions"] = list(state.get("decisions") or [])[-24:]
    base["matters"] = state.get("matters") or {}
    return base


# ---------------------------------------------------------------------------
# One door for a decision — the book's routes and the council both use it
# ---------------------------------------------------------------------------

MOTION_KINDS = ("start_work", "abandon_work", "take_loan", "repay_loan", "set_tax",
                "set_policy", "raise_retinue", "set_drill", "patrol_road", "hunt_road",
                # raise_toll removed 2026-10-17 (matters epic): trains carry no tolls, so the motion applied nothing. Restore it with an apply branch when tolls exist.
                "sponsor_train", "escort_train", "tallage", "pay_geld",
                "audit", "dismiss_officer", "build_walls", "ask_licence",
                "press_claim", "press_independence", "prisoner_fate",
                # matters epic P3: the docket's own motions (each has a proposal_line,
                # a table_facts line, a council_division.MOTION_SEAT entry, an
                # apply_decision branch below and a probe line)
                "press_case", "pardon_case", "release_sentence", "answer_instrument",
                # matters epic P6a: a petition answered by the council's word
                "answer_petition",
                # matters epic P6b: a feud the lord commands to peace, and the
                # succession clause of a legitimised child (db/matters.py owns
                # both apply bodies)
                "settle_feud", "succession_clause",
                # commodities B3: dearth edicts and coastal wrecks
                "econ_open_barn", "econ_buy_grain", "econ_forbid_export",
                "econ_assize", "econ_remit", "econ_claim_wreck", "econ_return_wreck",
                # C6 (offer a post): a filled post offered to another soul goes
                # before the table (household_roles.stage_handoff -> settle_handoff)
                "post_handoff",
                # Day-1 opening hooks (council-intro-rethink): concrete motions
                # for officer feuds, late-father bastard claims, hall scandals,
                # and winter cargo offers.
                "reconcile_officers", "hush_bastard", "legitimise_bastard",
                "deny_bastard", "hush_affair", "buy_cargo",
                # CASES C5a (R8): an inquiry ordered into a case, and closed
                # with no fault found (armed: it buries the matter); WP-A A2 adds charge_suspect
                "inquire", "close_inquiry", "charge_suspect",
                # crime-flow E1: the case page's orders on a soul in question, put to the table
                # (the same officer_missions starters the page's orders use)
                "search_suspect", "watch_suspect", "read_letters_suspect")


def release_sentence(conn, cid):
    """The lord lets a soul out of his gaol before the term is served: the body
    of justice_engine._gaol_release for ONE soul (the column to 0, the door law's
    let_out, the word by mouth). justice_engine has no public single-soul door;
    this reuses its two helpers rather than build a second release."""
    from db import justice_engine as je
    row = conn.execute("MATCH (c:Character {id: $c}) RETURN c.name, "
                       "coalesce(c.gaoled_until_day, 0)", {"c": cid})
    got = row.get_next() if row.has_next() else None
    if not got:
        return {"ok": False, "reason": "no_such_soul"}
    day_row = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    cur = day_row.get_next()[0] if day_row.has_next() else None
    d_ord = cur.toordinal() if cur else 0
    if int(got[1] or 0) <= d_ord:
        return {"ok": False, "reason": "they are not in the gaol"}
    conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = 0", {"id": cid})
    je._let_out_of_cell(conn, cid, d_ord)
    je._release_word(conn, cid, d_ord)
    return {"ok": True, "released": cid, "name": got[0] or ""}


def _ask_licence(conn, fe, pid, title_id, county_id):
    """The king's licence a market charter needs (D1). A crown grants its
    own; a vassal's liege grants it if he thinks no ill of the lord (one
    opinion read, at the moment of asking — an action, not a sweep) and his
    answer comes as a letter. Refused, it may be asked again next quarter."""
    state = fe._load_state(conn)
    lic = state.setdefault("licence", {})
    if lic.get(county_id):
        return {"ok": True, "granted": True, "already": True}
    asked = state.setdefault("licence_asked", {})
    row = fe._one(conn, "MATCH (g:GameState) RETURN g.current_date")
    day = row[0].toordinal() if row and row[0] else 0
    if day - int(asked.get(county_id, -999)) < 90:
        return {"ok": False, "reason": "asked_this_quarter"}
    asked[county_id] = day
    _pid, _top, liege_top, liege_holder = fe._player_top_and_liege(conn)
    granted, who = True, None
    if liege_top and liege_holder:
        who = liege_holder
        r = fe._one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) "
                          "RETURN o.score", {"a": liege_holder, "b": pid})
        granted = int((r[0] if r else 0) or 0) >= 0
    if granted:
        lic[county_id] = day
    fe._save_state(conn, state)
    if who:
        try:
            from db import instrument_cover
            # The answer is the clerk's sealed schedule (narration); the
            # liege's own words are the model-written cover beneath it.
            body = ("Under the seal: leave to charter the market is granted, "
                    "with its dues, saving the geld." if granted else
                    "Under the seal: leave to charter the market is not "
                    "granted this season. The lord may ask again.")
            instrument_cover.mint_sealed(conn, "charter_answer", who, pid, body)
        except Exception as exc:
            print(f"[finance] licence letter skipped: {exc}")
    return {"ok": True, "granted": granted, "from": who}


def apply_decision(conn, fe, pid, title_id, motion, by="lord"):
    """Carry out a structured motion {kind, args}. Returns the module's own
    envelope ({ok, reason?, ...}). Records it in finance_state.decisions."""
    kind = (motion or {}).get("kind") or ""
    args = dict((motion or {}).get("args") or {})
    works, pol, mil, loans, trains, aud = (_mod("finance_works"), _mod("finance_policy"),
                                           _mod("finance_military"), _mod("finance_loans"),
                                           _mod("merchant_travel"), _mod("finance_audit"))
    res = {"ok": False, "reason": "no_such_motion"}
    if kind == "press_case" and args.get("case_id") and args.get("doer_id"):
        # crime-flow FR12: 'Bring them to answer' from an open inquiry's card charges the doer ON
        # that case (deeds.press would mint a second case and leave the inquiry standing)
        # FR13 E1: an inquiry (or a closed one charge_suspect reopens) is charged on the case; a case that
        # already names ANOTHER soul is refused ("Withdraw the charge...") - deeds.press there bound a
        # second soul on it. A grievance / charge naming this very doer keeps the press (deeds.press:
        # grievance -> before the court; council_matters_probe G).
        try:
            from db import justice_engine as _je_pc
            _k = _je_pc.case_of(conn, args["case_id"]) or {}
        except Exception:
            _je_pc, _k = None, {}
        _press_deed = args.get("deed_id") or ""
        if not _press_deed and _k and _je_pc is not None:
            try:
                _press_deed = _je_pc._deed_id_of(conn, _k) or ""
            except Exception:
                _press_deed = ""
        _acc_pc = _k.get("accused_id") or ""
        _keep_press = (bool(_k) and _k.get("state") != "inquiry" and _acc_pc == args["doer_id"]
                       and not (_je_pc is not None and _je_pc._no_fault_closed(_k)))
        if not _keep_press:
            kind = "charge_suspect"
            args = {"case_id": args["case_id"], "accused_cid": args["doer_id"],
                    "accused_name": args.get("doer_name") or "", "crime": _k.get("crime") or "",
                    "case_label": args.get("matter") or "", "_press_deed": _press_deed}
    try:
        if kind == "start_work" and works:
            # the town and who pays (P10) are the motion's own: carried or decreed, they hold
            res = works.start_work(conn, pid, args.get("title_id") or title_id,
                                   args["county_id"], args["key"],
                                   place_id=args.get("place_id") or None,
                                   paid_by=args.get("paid_by") or "lord")
            if res.get("ok") and args.get("key") == "town_walls" and not res.get("lines"):
                from db import finance_matters as _fmat
                what = _fmat.work_phrase(dict(args, place_name=res.get("place_name") or args.get("place_name")),
                                         works._county_name(conn, args["county_id"]) or "the county")
                res["lines"] = [f"Work begins on {what}."]
        elif kind == "abandon_work" and works:
            res = works.abandon_work(conn, pid, title_id, args["county_id"])
        elif kind == "build_walls" and works:
            res = works.start_work(conn, pid, title_id, args["county_id"], "walls")
        elif kind == "set_tax":
            res = fe.set_tax(conn, pid, title_id, args.get("rate", "customary"))
        elif kind == "set_policy" and pol:
            # FR8c O8: the lean table names its own (top) title; the household's table binds there
            res = pol.set_policy(conn, pid, args.get("title_id") or title_id,
                                 **{k: v for k, v in args.items() if k != "title_id"})
        elif kind == "tallage" and pol:
            res = pol.tallage(conn, pid, title_id, args["county_id"])
        elif kind == "raise_retinue" and mil:
            # The marshal's ask is "one more man" (relative, `by`); the book's
            # control is a number (absolute, `n`).
            state_ = fe._load_state(conn)
            try:
                from db import knights as _kn
                _kn.migrate_player(conn, state_, title_id)
                _kn.sync(conn, state_, title_id)
            except Exception:
                pass
            cur = int(((state_.get("military") or {}).get(title_id) or {}).get("retinue", 0))
            n = int(args["n"]) if "n" in args else cur + int(args.get("by", 1))
            res = mil.set_retinue(conn, pid, title_id, n)
        elif kind == "set_drill" and mil:
            res = mil.set_drill(conn, pid, title_id, args.get("level", "none"))
        elif kind in ("patrol_road", "hunt_road") and mil:
            res = mil.assign(conn, pid, title_id, int(args.get("patrol", 1)),
                             int(args.get("escort", 0)))
        elif kind == "take_loan" and loans:
            res = loans.take(conn, pid, title_id, args.get("creditor_kind") or args.get("kind"),
                             int(args.get("principal_d", 0)))
        elif kind == "repay_loan" and loans:
            res = loans.repay(conn, pid, title_id, args["loan_key"], int(args.get("pence", 0)))
        elif kind == "sponsor_train" and trains:
            res = trains.sponsor(conn, pid, args["market_id"], args["good"])
        elif kind == "escort_train" and trains:
            res = trains.escort(conn, pid, args["trip_id"], int(args.get("men", 1)))
        elif kind == "pay_geld":
            res = fe.geld_respond(conn, "pay")
        elif kind == "audit" and aud:
            # an audit motion with no auditor named (an old card) takes the
            # first soul who could go over the rolls: chancellor first
            aud_cid = args.get("auditor_cid") or next(
                (a_["cid"] for a_ in _auditors(conn, pid)), "")
            # crime-flow E1: an audit from a case's card names the chest the crime was done on
            # (start_audit refuses a seal not his); every other audit is the council title's
            res = aud.start_audit(conn, pid, args.get("title_id") or title_id, aud_cid)
        elif kind == "dismiss_officer":
            # crime-flow E1: a dismissal from a case's card names the soul in question; the seat
            # must still be his, or it would put out whoever holds it now
            want = str(args.get("cid") or "")
            from db import officer_missions as _om_dis
            if want and _om_dis.seat_holder(
                    conn, pid, str(args.get("office") or "steward").strip().lower()) != want:
                res = {"ok": False, "reason": "they no longer hold that office"}
            else:
                res = _dismiss_officer(conn, fe, pid, title_id, args.get("office", "steward"))
        elif kind == "ask_licence":
            res = _ask_licence(conn, fe, pid, title_id, args["county_id"])
        elif kind in ("press_claim", "press_independence"):
            # The council's hearing (military options): the cause may now be
            # declared. Carried at the table or decreed by the lord.
            from db import war_declare
            cb_id = args.get("cb") or ("cb_independence" if kind == "press_independence"
                                       else "cb_succession")
            how = "decreed" if by == "decree" else "carried"
            war_declare.mark_heard(conn, cb_id, args["def_top"], how)
            res = {"ok": True, "heard": how}
        elif kind == "prisoner_fate":
            # The dungeon (Realm Statecraft 2.4, D5): carried or decreed, a
            # prisoner's fate settles through the dungeon's one door, which
            # re-checks that he is still held and still alive.
            from db import dungeon
            res = dungeon.council_settle(
                conn, pid, args, by="decree" if by == "decree" else "council")
        elif kind == "press_case":
            # The lord brings the deed before the court (the Accuse door:
            # deeds.press routes it to the moot, the shire or the church).
            from db import deed_witness, deeds
            from db import justice_engine as je
            did = args.get("deed_id") or ""
            if not did and args.get("case_id"):
                kase = je.case_of(conn, args["case_id"])
                did = je._deed_id_of(conn, kase) if kase else ""
            if not did:
                res = {"ok": False, "reason": "there is no deed on record to press"}
            elif args.get("doer_id") and not deed_witness.is_alive(conn, args["doer_id"]):
                res = {"ok": False, "reason": "the accused is dead"}
            else:
                # THE MOTION CARRIES ITS WITNESSES (bug inbox 10-30): read
                # afresh from the graph at the moment it is done - the word
                # that reached the lord, never the global list of who saw it.
                from db import matters as _mt_pc
                enr = _mt_pc.enrich_press_spec(conn, pid, {"kind": kind,
                                                           "args": args})
                eargs = dict((enr or {}).get("args") or {})
                # who bound him: the lord only when he decreed it himself; a council vote, an
                # absent council or a regent binds with no one (no thin cost on the lord)
                case_id = deeds.press(conn, pid, did, against=args.get("doer_id") or "",
                                      witnesses=eargs.get("witnesses") or [],
                                      bound_by=pid if by in ("lord", "decree") else "")
                res = ({"ok": True, "case_id": case_id} if case_id else
                       {"ok": False, "reason": "there is nothing to press"})
                if case_id:
                    _mt_pc.after_press(conn, pid, case_id, eargs, res)
        elif kind == "charge_suspect":
            from db import justice_engine as je
            cid_ = args.get("case_id") or ""
            acc_cid = args.get("accused_cid") or ""
            pre_doom = None
            try:
                import cases_api as _ca_cs
                pre_doom = _ca_cs._pre_doom(conn, cid_)
            except Exception:
                _ca_cs = None
            if cid_:
                je.reopen_inquiry(conn, cid_)
            kase = je.case_of(conn, cid_) if cid_ else None
            if kase and kase.get("accused_id"):
                res = {"ok": False, "reason": "Withdraw the charge to accuse another."}
            else:
                crime_ = args.get("crime") or (kase or {}).get("crime") or ""
                new_ev = False
                if kase and _ca_cs is not None:
                    try:
                        new_ev = _ca_cs.has_new_evidence(conn, pid, kase, acc_cid, crime_,
                                                         pre_doom=pre_doom)
                    except Exception as exc:
                        print(f"[finance] charge_suspect new_evidence skipped: {exc}")
                res = je.charge_from_inquiry(
                    conn, cid_, acc_cid, crime_, accuser_cid=pid,
                    new_evidence=new_ev,
                    bound_by=pid if by in ("lord", "decree") else "")
                if (res or {}).get("ok") and not res.get("existing"):
                    # a noble charged: the record names the shire and the quarter day it sits
                    # (12-02; by the accused's station, never his guilt)
                    try:
                        import cases_api as _ca_sh
                        _dw = _ca_sh._shire_day_words(conn, je.case_of(conn, res.get("case_id") or cid_) or {})
                        if _dw:
                            _ln = (f"{args.get('accused_name') or 'The accused'} is bound over to the "
                                   f"shire court, which sits on {_dw}.")
                            res["lines"] = list(res.get("lines") or []) + [_ln]
                            res["effect_line"] = _ln
                    except Exception as exc:
                        print(f"[finance] charge_suspect shire line skipped: {exc}")
                if (res or {}).get("ok") and args.get("_press_deed"):
                    # FR13 E1: the skim's _skim_pressed_steward_seated and the pieced_unknown
                    # reveal read the pressed mark
                    try:
                        from db import deeds as _dd_pc
                        _dd_pc.set_pressed(conn, pid, args["_press_deed"])
                    except Exception as exc:
                        print(f"[finance] press set_pressed skipped: {exc}")
        elif kind == "pardon_case":
            # The existing pardon doom; apply_doom accepts a case still in
            # 'grievance' or 'accused' (not yet heard).
            from db import drama_engine
            from db import justice_engine as je
            kase = je.case_of(conn, args["case_id"])
            if not kase:
                res = {"ok": False, "reason": "no such case"}
            else:
                r_ = je.apply_doom(conn, kase, "pardon", by="lord",
                                   at_abs=int(drama_engine.now_abs(conn)))
                res = {"ok": bool(r_.get("ok")),
                       "reason": r_.get("reason") or "", "doom": r_.get("doom")}
        elif kind == "inquire":
            # CASES C5a: an officer is sent to look into a case. The engine
            # (officer_missions.start_inquiry) is another phase's file.
            from db import officer_missions as om
            fn = getattr(om, "start_inquiry", None)
            if not callable(fn):
                res = {"ok": False, "reason": "the officers cannot be sent to inquire yet"}
            else:
                res = fn(conn, pid, args.get("case_id") or "",
                         args.get("officer_cid") or "")
        elif kind == "close_inquiry":
            from db import justice_engine as je
            res = je.close_inquiry(conn, args.get("case_id") or "",
                                   args.get("disposition") or "no_fault", by=pid)
        elif kind in ("search_suspect", "watch_suspect", "read_letters_suspect"):
            # crime-flow E1: the case page's orders on a soul in question, carried at the table:
            # the SAME starters POST /api/cases/search/order, /watch and /read_letters call (the
            # officers sit before him, so nothing travels); a refusal comes back as the reason
            from db import officer_missions as om
            cid_s = str(args.get("case_id") or "")
            if kind == "search_suspect":
                res = om.start_search(conn, pid, args.get("officer_cid") or "",
                                      args.get("target_cid") or "", cid_s)
                okey, who = "search", {"target_cid": args.get("target_cid") or ""}
            else:
                fn = om.start_watch if kind == "watch_suspect" else om.start_read_letters
                res = fn(conn, pid, args.get("watched_cid") or "",
                         officer_cid=args.get("officer_cid") or "", case_id=cid_s)
                okey = "watch" if kind == "watch_suspect" else "read_letters"
                who = {"cid": args.get("watched_cid") or ""}
            if res.get("ok"):
                try:        # an earlier order of his on that soul that did not land is answered now
                    from db import matter_post
                    matter_post.clear_order_failure(conn, matter_post.order_key(okey, who))
                except Exception as exc:
                    print(f"[finance] order failure not cleared: {exc}")
        elif kind == "release_sentence":
            res = release_sentence(conn, args["cid"])
        elif kind == "answer_instrument":
            from db import diplomacy
            res = diplomacy.answer(conn, args["iid"], args["choice"])
        elif kind == "answer_petition":
            from db import petitions
            res = petitions.answer(conn, pid, args["petition_id"], args["choice"])
        elif kind == "settle_feud":
            from db import matters
            res = matters.settle_feud(conn, pid, args["thread_id"])
        elif kind == "succession_clause":
            from db import matters
            res = matters.set_succession_clause(conn, pid, args["cid"], args["clause"])
        elif kind == "post_handoff":
            # C6: the table carried the handoff - the incumbent out, the offered
            # soul in, office_handed_off minted with the table as knowers
            # (household_roles.settle_handoff = appoint_post via_council)
            from db import household_roles
            row_h = fe._one(conn, "MATCH (g:GameState) RETURN g.current_date")
            day_h = row_h[0].toordinal() if row_h and row_h[0] else 0
            res = household_roles.settle_handoff(conn, args["handoff_id"], day_h)
            if res.get("ok") and res.get("lines"):
                res["effect_line"] = " ".join(str(x) for x in res["lines"] if x)
        elif kind == "reconcile_officers":
            res = _reconcile_officers(conn, pid, args)
        elif kind == "hush_bastard":
            res = _hush_bastard(conn, fe, pid, title_id, args)
        elif kind == "legitimise_bastard":
            res = _legitimise_bastard(conn, pid, args)
        elif kind == "deny_bastard":
            res = _deny_bastard(conn, pid, args)
        elif kind == "hush_affair":
            res = _hush_affair(conn, pid, args)
        elif kind == "buy_cargo":
            res = _buy_cargo(conn, fe, pid, title_id, args)
        elif kind.startswith("econ_"):
            from db import econ_edicts
            res = econ_edicts.apply(conn, fe, pid, title_id, motion, by=by)
    except KeyError as exc:
        res = {"ok": False, "reason": f"missing_arg:{exc}"}
    except Exception as exc:
        print(f"[finance] apply_decision {kind} failed: {exc}")
        res = {"ok": False, "reason": "failed"}
    try:
        state = fe._load_state(conn)
        log = state.setdefault("decisions", [])
        row = fe._one(conn, "MATCH (g:GameState) RETURN g.current_date")
        day = row[0].toordinal() if row and row[0] else 0
        log.append({"day": day, "title_id": title_id, "kind": kind, "args": args,
                    "by": by, "ok": bool(res.get("ok"))})
        del log[:-24]
        fe._save_state(conn, state)
    except Exception as exc:
        print(f"[finance] decision log skipped: {exc}")
    try:
        from db import matters
        matters.bump_epoch()      # a decision may settle or raise a docket matter
    except Exception as exc:
        print(f"[finance] matters epoch bump skipped: {exc}")
    return res


def _auditors(conn, pid):
    """The souls who could audit the rolls: the chancellor first, then the
    seneschal and chamberlain — officers of the lord's own council."""
    out = []
    try:
        res = conn.execute("MATCH (c:Character) WHERE c.council_of = $p "
                           "RETURN c.id, c.name, c.roles ORDER BY c.id", {"p": pid})
        while res.has_next():
            cid, name, roles = res.get_next()
            toks = {str(r).strip().lower() for r in (roles or [])}
            for office in ("chancellor", "seneschal", "chamberlain"):
                if office in toks:
                    out.append({"cid": cid, "name": name or cid, "office": office})
                    break
    except Exception as exc:
        print(f"[finance] auditors skipped: {exc}")
    out.sort(key=lambda a: ("chancellor", "seneschal", "chamberlain").index(a["office"]))
    return out


def _dismiss_officer(conn, fe, pid, title_id, office):
    """The council's motion to put an officer out. It goes through THE one
    door, council_engine.dismiss_officer (Realm Statecraft 2.5): the role
    comes off the soul, the steward/marshal snapshot is dropped so the next
    account re-takes it, the dismissed man thinks the worse of his lord (-20)
    and the deed of state is recorded; the seat is held empty for the grace
    before council_engine's ensure pass fills it.

    The man is the account's snapshot when he still holds the office, else
    whoever holds the seat now."""
    from db import council_engine
    from db import officer_missions as om
    office = str(office or "steward").strip().lower()
    state = fe._load_state(conn)
    snap = (state.get(office) or {}).get(title_id) if office in ("steward", "marshal") else None
    holder = om.seat_holder(conn, pid, office) if office in council_engine.SEATS else ""
    cid = (snap or {}).get("cid") or ""
    if cid != holder:
        cid = holder
    if not cid:
        return {"ok": False, "reason": "no_officer"}
    # bug 20261120-222930: an opening FEUD between two officers is over when one is
    # put out - read the live hook BEFORE the role comes off (afterwards it is no
    # longer live) and mark it resolved, so the baked opening:feud is never re-offered
    _feud_kind = ""
    try:
        from db import opening_hook
        _h = opening_hook.live_hook(conn)
        if _h and _h.get("kind") == "feud" and cid in {str(c.get("id")) for c in (_h.get("cast") or ())}:
            _feud_kind = "feud"
    except Exception as exc:
        print(f"[finance] opening feud read skipped: {exc}")
    res = council_engine.dismiss_officer(conn, pid, office, cid=cid)
    if not res.get("ok"):
        return {"ok": False, "reason": res.get("reason") or "failed"}
    if _feud_kind:
        opening_hook.mark_resolved(conn, _feud_kind, "dismissed")
    if office == "steward":
        try:
            st_after = fe._load_state(conn)
            al = (st_after.get("audit_last") or {}).get(title_id)
            if isinstance(al, dict) and al.get("found") and not al.get("heard"):
                al["heard"] = True
                fe._save_state(conn, st_after)
        except Exception as exc:
            print(f"[finance] steward dismiss audit mark_heard skipped: {exc}")
    return {"ok": True, "dismissed": cid, "office": office,
            "deed_id": res.get("deed_id")}


# ---------------------------------------------------------------------------
# Day-1 opening-hook decision handlers (every esteem move via virtues.judge)
# ---------------------------------------------------------------------------

def _char_name(conn, cid, fallback="someone"):
    if not cid:
        return fallback
    try:
        r = conn.execute("MATCH (c:Character {id: $c}) RETURN c.name ORDER BY c.id LIMIT 1",
                         {"c": cid})
        if r.has_next():
            v = r.get_next()[0]
            if v:
                return str(v)
    except Exception:
        pass
    return fallback


def _char_alive(conn, cid):
    if not cid:
        return False
    try:
        r = conn.execute(
            "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false) ORDER BY c.id LIMIT 1",
            {"c": cid},
        )
        return bool(r.has_next() and not r.get_next()[0])
    except Exception:
        return False


def _seated_witnesses(conn, pid, exclude=()):
    """Living seated councillors of `pid` (plus any extra checks), ordered by id."""
    out = []
    skip = {pid or "", *(exclude or ())}
    try:
        from db import opening_hook as _oh
        seats = _oh.seat_titles()
        r = conn.execute(
            "MATCH (c:Character) WHERE c.council_of = $p "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.roles ORDER BY c.id",
            {"p": pid},
        )
        while r.has_next():
            cid, roles = r.get_next()
            if cid and cid not in skip and any(role in seats for role in (roles or [])):
                out.append(cid)
    except Exception:
        pass
    return out


def _judge_opening_deed(conn, pid, deed_id, kind, witnesses, *, facts=(),
                        graced=(), wronged=(), why=""):
    """Route every esteem effect of an opening-hook ruling through virtues.judge()."""
    if not pid or not witnesses:
        return
    try:
        from db import virtues
        shows, betrays = virtues.deed_virtues_for(kind, facts)
        graced_set = set(graced or ())
        wronged_set = set(wronged or ())
        seen = set()
        for w in witnesses:
            if not w or w == pid or w in seen:
                continue
            seen.add(w)
            virtues.judge(
                conn, w, pid, shows, betrays, virtues.W_FIRSTHAND,
                why or kind, deed_id=str(deed_id or ""),
                graced=(w in graced_set), wronged=(w in wronged_set),
            )
    except Exception as exc:
        print(f"[finance] virtues.judge for {kind} skipped: {exc}")


def _reconcile_officers(conn, pid, args):
    """Command two feuding councillors to end their open rivalry."""
    from db import deeds, drama_engine as de, opening_hook as _oh
    a_id = str(args.get("a_id") or "")
    b_id = str(args.get("b_id") or "")
    if not a_id or not b_id or a_id == b_id:
        return {"ok": False, "reason": "missing_officers"}
    if not (_char_alive(conn, a_id) and _char_alive(conn, b_id)):
        return {"ok": False, "reason": "one of the officers is no longer living"}
    a_name = str(args.get("a_name") or _char_name(conn, a_id, "the first officer"))
    b_name = str(args.get("b_name") or _char_name(conn, b_id, "the second officer"))
    # Sever IS_RIVAL both ways and lift mutual opinion out of rivalry band.
    conn.execute("MATCH (a:Character {id: $a})-[r:IS_RIVAL]-(b:Character {id: $b}) DELETE r",
                 {"a": a_id, "b": b_id})
    for x, y in ((a_id, b_id), (b_id, a_id)):
        cur = 0
        try:
            rr = conn.execute(
                "MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) "
                "RETURN o.score ORDER BY o.score LIMIT 1",
                {"a": x, "b": y},
            )
            if rr.has_next():
                cur = int(rr.get_next()[0] or 0)
        except Exception:
            cur = -85
        bump = max(35, -20 - cur)
        de._bump_edge(conn, x, y, "OPINION_OF", bump)
    did = deeds.record(
        conn, "reconciled", pid, partner_ids=[a_id, b_id],
        text=f"Commanded {a_name} and {b_name} to lay down their quarrel at the council table",
        origin="play", crime_key="",
    )
    wits = _seated_witnesses(conn, pid)
    all_w = list(dict.fromkeys([a_id, b_id, *wits]))
    if did:
        for w in all_w:
            try:
                deeds.learn(conn, w, did, "moot", feel=False, queue=False)
            except Exception:
                pass
    _judge_opening_deed(conn, pid, did, "reconciled", all_w,
                        why="commanded officers to reconcile")
    _oh.mark_resolved(conn, "feud", "reconciled")
    line = f"You command {a_name} and {b_name} to lay down their quarrel; their open rivalry is ended."
    return {"ok": True, "deed_id": did, "lines": [line], "effect_line": line}


def _hush_bastard(conn, fe, pid, title_id, args):
    """Pay hush coin to keep a late-father bastard's claim buried."""
    from db import deeds, drama_engine as de, finance_model as fm, opening_hook as _oh, purse
    cid = str(args.get("cid") or "")
    if not cid or not _char_alive(conn, cid):
        return {"ok": False, "reason": "no_such_soul"}
    b_name = str(args.get("name") or _char_name(conn, cid, "the claimant"))
    want = max(0, int(args.get("pence") or 0))
    paid = 0
    if want > 0 and title_id:
        paid = int(purse.transfer(
            conn, (purse.TITLE, title_id), (purse.CHAR, cid), want,
            f"hush coin to bury {b_name}'s claim of blood", partial=True, by=pid,
        ) or 0)
    de._bump_edge(conn, cid, pid, "OPINION_OF", -10)
    amt_s = fm.fmt_lsd(paid) if paid > 0 else "hush money"
    did = deeds.record(
        conn, "complicity", pid, victim_id=cid, facts=["hushed_bastard"],
        text=f"Paid {amt_s} to hush {b_name}'s claim of blood",
        origin="play", crime_key="",
    )
    wits = _seated_witnesses(conn, pid)
    all_w = list(dict.fromkeys([cid, *wits]))
    if did:
        for w in all_w:
            try:
                deeds.learn(conn, w, did, "moot", feel=False, queue=False)
            except Exception:
                pass
    _judge_opening_deed(conn, pid, did, "complicity", all_w,
                        facts=["hushed_bastard"], why="hushed a bastard's claim")
    _oh.mark_resolved(conn, "father_bastard", "hushed")
    line = (f"You pay {fm.fmt_lsd(paid)} to quiet {b_name}'s claim; the matter is buried for now."
            if paid > 0 else f"You command silence over {b_name}'s claim; the matter is buried for now.")
    return {"ok": True, "paid_d": paid, "deed_id": did, "lines": [line], "effect_line": line}


def _legitimise_bastard(conn, pid, args):
    """Acknowledge and legitimise a late-father bastard into the house."""
    from db import deeds, drama_engine as de, opening_hook as _oh
    cid = str(args.get("cid") or "")
    father_id = str(args.get("father_id") or "")
    if not cid or not _char_alive(conn, cid):
        return {"ok": False, "reason": "no_such_soul"}
    b_name = str(args.get("name") or _char_name(conn, cid, "the claimant"))
    try:
        conn.execute("MATCH (c:Character {id: $c}) SET c.birth_status = 'legitimized', c.is_noble = true",
                     {"c": cid})
    except Exception:
        conn.execute("MATCH (c:Character {id: $c}) SET c.birth_status = 'legitimized'",
                     {"c": cid})
    if not father_id:
        try:
            fr = conn.execute(
                "MATCH (f:Character)-[:IS_PARENT_OF]->(p:Character {id: $p}) "
                "WHERE f.gender = 'Male' RETURN f.id ORDER BY f.id LIMIT 1",
                {"p": pid},
            )
            if fr.has_next():
                row_f = fr.get_next()
                if row_f and row_f[0]:
                    father_id = str(row_f[0])
        except Exception:
            pass
    if father_id:
        try:
            has_p = conn.execute(
                "MATCH (f:Character {id: $f})-[:IS_PARENT_OF]->(c:Character {id: $c}) "
                "RETURN f.id ORDER BY f.id LIMIT 1",
                {"f": father_id, "c": cid},
            )
            if not has_p.has_next():
                conn.execute(
                    "MATCH (f:Character {id: $f}), (c:Character {id: $c}) "
                    "CREATE (f)-[:IS_PARENT_OF]->(c)",
                    {"f": father_id, "c": cid},
                )
            has_c = conn.execute(
                "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(f:Character {id: $f}) "
                "RETURN c.id ORDER BY c.id LIMIT 1",
                {"f": father_id, "c": cid},
            )
            if not has_c.has_next():
                conn.execute(
                    "MATCH (c:Character {id: $c}), (f:Character {id: $f}) "
                    "CREATE (c)-[:IS_CHILD_OF]->(f)",
                    {"f": father_id, "c": cid},
                )
        except Exception as exc:
            print(f"[finance] legitimise parentage link skipped: {exc}")
    # Trueborn siblings / children feel the dilution; the legitimised bastard is grateful.
    de._bump_edge(conn, cid, pid, "OPINION_OF", 25)
    kin_ids = []
    try:
        kr = conn.execute(
            "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(k:Character) "
            "WHERE coalesce(k.is_dead, false) = false AND k.id <> $c "
            "RETURN DISTINCT k.id ORDER BY k.id",
            {"p": pid, "c": cid},
        )
        while kr.has_next():
            kid = kr.get_next()[0]
            if kid:
                kin_ids.append(kid)
        sr = conn.execute(
            "MATCH (par:Character)-[:IS_PARENT_OF]->(p:Character {id: $p}), "
            "(par)-[:IS_PARENT_OF]->(s:Character) "
            "WHERE s.id <> $p AND s.id <> $c AND coalesce(s.is_dead, false) = false "
            "RETURN DISTINCT s.id ORDER BY s.id",
            {"p": pid, "c": cid},
        )
        while sr.has_next():
            sid = sr.get_next()[0]
            if sid and sid not in kin_ids:
                kin_ids.append(sid)
    except Exception:
        pass
    for kid in kin_ids:
        de._bump_edge(conn, kid, pid, "OPINION_OF", -10)
    try:
        from db import death_engine
        death_engine.ensure_schema(conn)
        tr = conn.execute(
            "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN DISTINCT t.id ORDER BY t.id",
            {"p": pid},
        )
        tids = []
        while tr.has_next():
            tid_r = tr.get_next()[0]
            if tid_r:
                tids.append(tid_r)
        for tid_r in tids:
            death_engine.refresh_heirs(conn, tid_r)
    except Exception as exc:
        print(f"[finance] legitimise refresh_heirs skipped: {exc}")
    did = deeds.record(
        conn, "favour", pid, subject_ids=[cid], beneficiary_ids=[cid],
        facts=["legitimised_bastard"],
        text=f"Acknowledged and legitimised {b_name} as blood of the house",
        origin="play", crime_key="",
    )
    wits = _seated_witnesses(conn, pid)
    all_w = list(dict.fromkeys([cid, *wits, *kin_ids]))
    if did:
        for w in all_w:
            try:
                deeds.learn(conn, w, did, "moot", feel=False, queue=False)
            except Exception:
                pass
    _judge_opening_deed(conn, pid, did, "favour", all_w,
                        facts=["legitimised_bastard"], graced=(cid,),
                        why="acknowledged and legitimised a bastard")
    _oh.mark_resolved(conn, "father_bastard", "legitimised")
    line = f"You acknowledge and legitimise {b_name} before the house; the line of blood is updated."
    return {"ok": True, "deed_id": did, "lines": [line], "effect_line": line}


def _deny_bastard(conn, pid, args):
    """Publicly deny a bastard's claim of blood and cast them out."""
    from db import deeds, drama_engine as de, opening_hook as _oh
    cid = str(args.get("cid") or "")
    if not cid or not _char_alive(conn, cid):
        return {"ok": False, "reason": "no_such_soul"}
    b_name = str(args.get("name") or _char_name(conn, cid, "the claimant"))
    de._bump_edge(conn, cid, pid, "OPINION_OF", -40)
    for x, y in ((cid, pid), (pid, cid)):
        try:
            ex = conn.execute(
                "MATCH (a:Character {id: $a})-[:IS_RIVAL]->(b:Character {id: $b}) "
                "RETURN a.id ORDER BY a.id LIMIT 1",
                {"a": x, "b": y},
            )
            if not ex.has_next():
                conn.execute(
                    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                    "CREATE (a)-[:IS_RIVAL]->(b)",
                    {"a": x, "b": y},
                )
        except Exception:
            pass
    did = deeds.record(
        conn, "slight", pid, victim_id=cid, facts=["denied_bastard"],
        text=f"Publicly denied {b_name}'s claim of blood and cast them out",
        origin="play", crime_key="",
    )
    wits = _seated_witnesses(conn, pid)
    all_w = list(dict.fromkeys([cid, *wits]))
    if did:
        for w in all_w:
            try:
                deeds.learn(conn, w, did, "moot", feel=False, queue=False)
            except Exception:
                pass
    _judge_opening_deed(conn, pid, did, "slight", all_w,
                        facts=["denied_bastard"], wronged=(cid,),
                        why="denied a bastard's claim")
    _oh.mark_resolved(conn, "father_bastard", "denied")
    line = f"You publicly deny {b_name}'s claim and turn them from the house; they leave an open enemy."
    return {"ok": True, "deed_id": did, "lines": [line], "effect_line": line}


def _hush_affair(conn, pid, args):
    """Command silence over an exposed affair or hall scandal and close the matter."""
    from db import deeds, drama_engine as de, opening_hook as _oh
    a_id = str(args.get("a_id") or "")
    b_id = str(args.get("b_id") or "")
    src_deed = str(args.get("deed_id") or "")
    parties = [x for x in (a_id, b_id) if x and _char_alive(conn, x)]
    if src_deed:
        try:
            deeds.set_outcome(conn, src_deed, "hushed", absolved=True, absolved_by="lord")
        except Exception as exc:
            print(f"[finance] hush_affair deed outcome skipped: {exc}")
    for x in parties:
        de._bump_edge(conn, x, pid, "OPINION_OF", 15)
    names = [_char_name(conn, x) for x in parties]
    who_txt = " and ".join(names) if names else "the hall scandal"
    did = deeds.record(
        conn, "complicity", pid, partner_ids=parties, beneficiary_ids=parties,
        facts=["hushed_scandal"],
        text=f"Commanded the hall to keep silence over {who_txt}",
        origin="play", crime_key="",
    )
    wits = _seated_witnesses(conn, pid)
    all_w = list(dict.fromkeys([*parties, *wits]))
    if did:
        for w in all_w:
            try:
                deeds.learn(conn, w, did, "moot", feel=False, queue=False)
            except Exception:
                pass
    _judge_opening_deed(conn, pid, did, "complicity", all_w,
                        facts=["hushed_scandal"], graced=parties,
                        why="hushed a scandal in the hall")
    _oh.mark_resolved(conn, "exposed", "hushed")
    line = f"You command silence over {who_txt}; no charge is laid before the court."
    return {"ok": True, "deed_id": did, "lines": [line], "effect_line": line}


def _buy_cargo(conn, fe, pid, title_id, args):
    """Buy (or refuse) an outland merchant captain's winter cargo offer."""
    from db import cogs, deeds, econ, finance_model as fm, opening_hook as _oh, purse
    offer_id = str(args.get("offer_id") or "")
    refuse = bool(args.get("refuse"))
    county_id = str(args.get("county_id") or "")
    county_name = str(args.get("county_name") or "the county")
    good = str(args.get("good") or "grain_sack")
    units = float(args.get("units") or 16.0)
    try:
        default_unit_d = max(1, int(cogs._lifeline_unit_d(good)))
    except Exception:
        default_unit_d = 20
    unit_d = max(1, int(args.get("unit_d") or default_unit_d))

    if refuse:
        if offer_id:
            try:
                cogs.refuse_lifeline(conn, pid, offer_id)
            except Exception:
                pass
        _oh.mark_resolved(conn, "wreck_or_cargo", "refused")
        line = "You turn the outland merchant away; the chest keeps its silver."
        return {"ok": True, "refused": True, "lines": [line], "effect_line": line}

    bought, paid = 0.0, 0
    used_native = False
    if offer_id:
        try:
            r = cogs.accept_lifeline(conn, pid, offer_id)
            if r.get("ok"):
                bought = float(r.get("bought") or units)
                paid = int(r.get("paid_d") or 0)
                used_native = True
            elif r.get("reason") == "short_coin":
                return {"ok": False, "reason": "The chest does not hold enough coin for the merchant's price."}
        except Exception as exc:
            print(f"[finance] accept_lifeline fallback: {exc}")

    if not used_native:
        cost = int(round(units * unit_d))
        bal = int(purse.balance(conn, (purse.TITLE, title_id))) if title_id else 0
        if bal < unit_d:
            return {"ok": False, "reason": "The chest does not hold enough coin for the merchant's price."}
        can_buy = min(int(units), bal // unit_d)
        want_pay = can_buy * unit_d
        paid = int(purse.transfer(
            conn, (purse.TITLE, title_id), None, want_pay,
            f"winter stores from outland merchant for {county_name}", partial=True, by=pid,
        ) or 0)
        bought = float(can_buy)
        if county_id and bought > 0:
            try:
                est = econ.load(conn)
                c = econ.county(est, county_id)
                st = c.setdefault("stock", {})
                st[good] = round(float(st.get(good, 0.0) or 0.0) + bought, 2)
                econ.save(conn, est)
            except Exception as exc:
                print(f"[finance] buy_cargo stock credit skipped: {exc}")

    did = deeds.record(
        conn, "favour", pid, county_id=county_id, facts=["winter_stores"],
        text=f"Bought {int(bought)} sacks of winter stores for {county_name} at {fm.fmt_lsd(paid)}",
        origin="play", crime_key="",
    )
    wits = _seated_witnesses(conn, pid)
    if did:
        for w in wits:
            try:
                deeds.learn(conn, w, did, "moot", feel=False, queue=False)
            except Exception:
                pass
    _judge_opening_deed(conn, pid, did, "favour", wits,
                        facts=["winter_stores"], why="bought winter stores for the county")
    _oh.mark_resolved(conn, "wreck_or_cargo", "bought")
    line = f"You buy {int(bought)} sacks of winter stores for {county_name} at {fm.fmt_lsd(paid)}."
    return {"ok": True, "bought": bought, "paid_d": paid, "deed_id": did,
            "lines": [line], "effect_line": line}


def _opening_works_live(conn, t, ctx, today_ord, d_ord=None):
    """True while the steward's Day-1 works proposal (db/opening_works.py) stands
    on title `t`: its own title, or (a Duke's or King's top title) one whose
    counties hold the proposal's county. FR8c O6: stamped here first when the
    strike runs before anything else asked (ensure is a no-op after Day 1)."""
    if conn is None or not t.get("is_player"):
        return False
    try:
        from db import opening_works
        holder = t.get("holder") or t.get("holder_cid") or None
        opening_works.ensure(conn, holder, today_ord)
        # FR13 E6: the week bound reads the SIMULATED month's day (a skip strikes months ahead)
        rec = opening_works.live(conn, holder, today=d_ord)
        return bool(rec) and (rec.get("title_id") == t["id"]
                              or rec.get("county_id") in (ctx.get("county_ids") or ()))
    except Exception as exc:
        print(f"[finance] opening works read skipped: {exc}")
        return False
