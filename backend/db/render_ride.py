"""render_ride.py - THE RENDER RIDE (Living Towns P3, user 2026-11-09: "the reeve rides to the
keep monthly with the render in REAL coin and accounts in person"; "bandits can take it").

On account day each town and village of the lord's SEAT county sends its share of the month's
render to the keep in its head's hands (reeves.py: the HEADS edge). Two things that were statistics
become events with names, and REPLACE those statistics for that county (never both):

  * the roads' cut (finance_roads.banditry_mult) -> a robbery roll per reeve; what the outlaws
    take goes into a real outlaw's purse, or stays among the county's folk when no outlaw soul
    exists. Never burned.
  * the graft cut (graft.graft_mult, whose coin was burned) -> a crooked reeve's own skim, paid
    into his own purse and recorded as his `embezzlement` deed.

THE RIDE IS SETTLED BY RULE, inside finance_engine._run_month, at the moment the month's account
is struck. It is NOT a journey row: a soul's road journey moves only on the deliberate Wait, the
lord's own ride and the Span (tick_engine._advance_journeys), never while he walks, talks or
sleeps, so a reeve on the road could stand frozen while the month ran without his coin; and
noble_travel._build_trip makes no row at all for a ride of an hour or less, which is what a seat
town's is. The fiction: the reeves rode in at first light and the chest was counted at dawn. What
the lord SEES is render day (db/render_day.py): the reeves in his hall, each knowing his figures.

Every county that does not ride (every NPC lord's, and a player's second county) keeps the
statistical cuts exactly as they were.

The three phases, and why they are separate:
  plan()          READS ONLY, before finance_sweep.drain is called, so a county that cannot ride
                  (no places, not the seat county) falls back to the statistical cuts whole.
  resolve()       no reads of the world: hashes and arithmetic on the plan. Its purse statements go
                  into the month's own atomic transaction; its notes go into the finance state,
                  which daily_pass restores if the month rolls back.
  after_commit()  the deeds and the word to the lord: they need the month committed (a Deed node
                  cannot be learnt before it exists).

All dice are h01-keyed on (place, month): a reload before the 1st meets the same robbery.
"""

# p(robbed) = banditry / ROB_P_DIV (capped); the share taken is uniform in [ROB_TAKE_MIN, 1.0] of
# what he carries, mean 0.75. Expected loss = (b / 150) * 0.75 = b / 200 of the share: exactly the
# statistical cut it replaces (finance_roads.banditry_mult: 1 - b/200).
ROB_P_DIV = 150.0
ROB_P_MAX = 0.9
ROB_TAKE_MIN = 0.5
# A crooked reeve never keeps back more than this share of what he carries.
SKIM_CAP = 0.6
# The written souls of his own town who piece a skim together from the short render (the town's
# bookkeepers): so the yearly choosing (db/reeve_choosing.py, 'crooked': two written souls of the
# place know his embezzlement) can ever come to pass in play. A skim is a PRIVATE deed - nobody
# else would hear of it.
SKIM_KNOWN_MAX = 2
RECEIPT_HISTORY_MONTHS = 6

_GOLD_STMT = "MATCH (c:Character {id: $p}) SET c.gold = coalesce(c.gold, 0) + $d"


def _fe():
    from db import finance_engine
    return finance_engine


def seat_county(conn, lord_cid):
    """The county the lord's own seat stands in (reeves.seat_circle's rule), or ''."""
    if not lord_cid:
        return ""
    try:
        from db import calendar_view
        cid = (calendar_view._seat(conn, lord_cid) or {}).get("county_id") or ""
        if cid:
            return cid
    except Exception:
        pass
    try:
        from db import titles
        _tid, loc_id = titles.primary_seat(conn, lord_cid)
        return loc_id or ""
    except Exception:
        return ""


def plan(conn, title, county, drow, mkey):
    """Who carries this county's render this month, or None when the county does not ride (then
    the caller keeps the statistical cuts). READS ONLY: it stamps no reeve and heals nothing (a
    place with no living head simply sends its share in whole). -> {"county", "lord", "towns":
    [{"sid", "name", "style", "head", "head_name", "w", "honest", "outlaw"}], "principal": index}."""
    lord = title.get("holder") or ""
    if not (title.get("is_player") and lord and county):
        return None
    if seat_county(conn, lord) != county:
        return None
    fe = _fe()
    from db import finance_model as fm, finance_audit as aud, clergy_gen
    rows = fe._rows(
        conn,
        "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Settlement' OR s.type = 'Village' "
        "RETURN s.id, s.name, s.type, s.blob ORDER BY s.id",
        {"id": county})
    if not rows:
        return None
    places = [(r[0], r[1] or "", r[2], clergy_gen._blob(r[3])) for r in rows]
    towns_only = [p for p in places if p[2] == "Settlement"]
    principal_sid = next((p[0] for p in towns_only if p[3].get("seat")), None)
    if principal_sid is None:
        principal_sid = (towns_only or places)[0][0]
    heads = {}
    try:
        for sid, cid, name in fe._rows(
                conn,
                # the newest holder first, as reeves._read_and_heal_head and towns_book.view
                # choose among duplicates (a read here heals nothing)
                "MATCH (c:Character)-[h:HEADS]->(l:LocationNode) "
                "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
                "RETURN l.id, c.id, c.name "
                "ORDER BY l.id, coalesce(h.since_day, 0) DESC, c.id",
                {"ids": [p[0] for p in places]}):
            heads.setdefault(sid, (cid, name or ""))
    except Exception as exc:
        # a world from before the HEADS table: nobody carries, every share arrives whole
        print(f"[render-ride] heads unread ({county}): {exc}")
    rich = fe._county_wealth_mult(drow) >= fm.CITY_WEALTH_MULT_MIN
    from db import justice_engine
    towns, principal = [], 0
    for sid, name, stype, blob in places:
        if sid == principal_sid:
            # the seat answers for the county's scattered hides too (finance_engine._render_base)
            w = float((fm.RENDER_CITY_M if rich else fm.RENDER_TOWN_M) + fm.RENDER_COUNTY_BASE_M)
            principal = len(towns)
        elif stype == "Settlement":
            w = fm.RENDER_TOWN_M * 0.5
        else:
            w = float(fm.RENDER_VILLAGE_M)
        head, head_name = heads.get(sid, ("", ""))
        style = "Reeve"
        if stype == "Settlement" and clergy_gen._kind(name, blob) == "City":
            style = "Mayor"
        honest = True
        outlaw = ""
        if head:
            try:
                honest = bool(aud.honest_of(conn, head, fe.h01, lord))
            except Exception:
                honest = True
            try:
                # (cid, name) or (None, None): unpack it, a bare tuple is always truthy
                outlaw, _oname = justice_engine.pick_outlaw(conn, f"render|{sid}|{mkey}")
            except Exception:
                outlaw = ""
        # THE FARM OF THE RENDER (db/town_liberties.py): a place that holds it pays a twelfth of its
        # fixed yearly farm at the account, in place of its weighted share (farm_due / resolve)
        try:
            from db import town_liberties
            farm_m = town_liberties.farm_month_of_blob(blob)
        except Exception:
            farm_m = 0
        towns.append({"sid": sid, "name": name, "style": style, "head": head,
                      "head_name": head_name, "w": w, "honest": honest,
                      "outlaw": outlaw or "", "farm_m": int(farm_m)})
    return {"county": county, "lord": lord, "towns": towns, "principal": principal}


def farm_due(pl, due_d):
    """THE FARM, as the county's bill. The folk are asked for `due_d` in all (the weighted render);
    a place that FARMS its render pays its fixed farm instead of the weighted share it would have
    borne, so the bill becomes due_d - (the shares the farmers would have paid) + (their farms).
    The lord's receipt for the county moves by exactly that, and it moves through the folk's
    purses (finance_engine's _folk_take, the one drain), never out of the air. A county where
    nobody farms is returned whole. Pure on the plan; remembers the figures on it."""
    towns = pl.get("towns") or []
    due_d = max(0, int(due_d))
    farmers = [t for t in towns if int(t.get("farm_m") or 0) > 0]
    pl["farm_adjust_d"] = 0
    if not farmers:
        return due_d
    total_w = sum(t["w"] for t in towns) or 1.0
    normal = sum(int(due_d * t["w"] / total_w) for t in farmers)
    farms = sum(int(t["farm_m"]) for t in farmers)
    pl["farm_adjust_d"] = farms - normal
    return max(0, due_d - normal + farms)


def month_shares(carried_d, weights, farm_ms, principal):
    """THE ONE ARITHMETIC of a month's render shares, for the ride (resolve) and for the lord's own
    eyes (live_town_figures): `weights` per place, `farm_ms` the monthly farm of each (0 = none),
    `principal` the seat's index. A farmer's share is his fixed farm (never more than the month
    brought); the others divide the rest by weight; the rounding rides with the seat, or the first
    place that does not farm. The shares sum to carried_d to the penny."""
    carried_d = max(0, int(carried_d))
    total_w = sum(weights) or 1.0
    shares = [int(carried_d * w / total_w) for w in weights]
    shares[principal] += carried_d - sum(shares)       # the rounding rides with the seat
    if any(int(f or 0) > 0 for f in farm_ms):
        left = carried_d
        shares = [0] * len(weights)
        for i, fm_ in enumerate(farm_ms):
            fm_ = int(fm_ or 0)
            if fm_ > 0:
                shares[i] = min(fm_, left)
                left -= shares[i]
        free = [i for i, f in enumerate(farm_ms) if int(f or 0) <= 0]
        free_w = sum(weights[i] for i in free) or 1.0
        for i in free:
            shares[i] = int(left * weights[i] / free_w)
        rest = carried_d - sum(shares)
        home = principal if principal in free else (free[0] if free else principal)
        shares[home] += rest
    return shares


def resolve(pl, state, blob, carried_d, d_ord, mkey):
    """Settle the month's ride: every penny of `carried_d` (what the commons paid, plus a mine's
    share) is delivered, robbed or kept back. No reads of the world. -> the ride:
      {"mkey", "county", "lord", "carried_d", "delivered_d", "robbed_d", "skim_d", "to_folk_d",
       "stmts": [(cypher, params)] for the month's transaction,
       "towns": {sid: {"name", "style", "head", "head_name", "share_d", "robbed_d", "skim_d",
                       "delivered_d", "outlaw"}}}
    and writes state["render_rides"] (this month, the truth) and state["town_reports"] (what each
    head REPORTED, dated: the Towns book's one source)."""
    fe = _fe()
    from db import finance_roads as roads, graft
    carried_d = max(0, int(carried_d))
    towns = pl["towns"]
    shares = month_shares(carried_d, [t["w"] for t in towns],
                          [int(t.get("farm_m") or 0) for t in towns], pl["principal"])

    b = roads.banditry_of(blob) if blob else 0
    p_rob = min(ROB_P_MAX, max(0.0, b / ROB_P_DIV))
    cut = max(0.0, 1.0 - float(graft.graft_mult(blob))) if blob else 0.0
    # THE QUIET WEEK: a ride only exists for the player's own seat county (plan), so in the
    # game's first week nothing is robbed or kept back on it - the opening crime is the only
    # one at his seat (user, 11-24). The render arrives whole.
    from db import finance_audit
    if finance_audit.in_quiet_week(d_ord):
        p_rob, cut = 0.0, 0.0

    recs = []
    for t, share in zip(towns, shares):
        robbed = 0
        if t["head"] and share > 0 and fe.h01(f"render_rob|{t['sid']}|{mkey}") < p_rob:
            frac = ROB_TAKE_MIN + (1.0 - ROB_TAKE_MIN) * fe.h01(f"render_take|{t['sid']}|{mkey}")
            robbed = max(1, min(share, int(round(share * frac))))
        recs.append({"sid": t["sid"], "name": t["name"], "style": t["style"], "head": t["head"],
                     "head_name": t["head_name"], "share_d": share, "robbed_d": robbed,
                     "skim_d": 0, "outlaw": t["outlaw"] if robbed else "",
                     "_honest": t["honest"]})
    # The skim: the county's graft sets how much the crooked dare; WHO is crooked is personal.
    in_hand = [r for r in recs if r["head"]]
    crooked = [r for r in in_hand if not r["_honest"] and r["share_d"] - r["robbed_d"] > 0]
    target = int(round(cut * sum(r["share_d"] - r["robbed_d"] for r in in_hand)))
    if crooked and target > 0:
        base = sum(r["share_d"] - r["robbed_d"] for r in crooked)
        for r in crooked:
            holds = r["share_d"] - r["robbed_d"]
            r["skim_d"] = max(0, min(int(holds * SKIM_CAP), int(target * holds / base)))

    stmts, to_folk, out = [], 0, {}
    for r in recs:
        r.pop("_honest")
        r["delivered_d"] = r["share_d"] - r["robbed_d"] - r["skim_d"]
        if r["robbed_d"]:
            if r["outlaw"]:
                stmts.append((_GOLD_STMT, {"p": r["outlaw"], "d": int(r["robbed_d"])}))
            else:
                to_folk += r["robbed_d"]      # no outlaw soul to hold it: it stays among the folk
        if r["skim_d"]:
            stmts.append((_GOLD_STMT, {"p": r["head"], "d": int(r["skim_d"])}))
        out[r["sid"]] = r
    ride = {"mkey": mkey, "county": pl["county"], "lord": pl["lord"], "day": int(d_ord),
            "carried_d": carried_d,
            "delivered_d": sum(r["delivered_d"] for r in recs),
            "robbed_d": sum(r["robbed_d"] for r in recs),
            "skim_d": sum(r["skim_d"] for r in recs),
            "to_folk_d": to_folk, "stmts": stmts, "towns": out}
    if ride["delivered_d"] + ride["robbed_d"] + ride["skim_d"] != carried_d or ride["delivered_d"] < 0:
        raise ValueError(f"render ride does not sum ({pl['county']} {mkey}): {ride}")

    # Nothing of `state` is touched above this line: if the sums had not held, the caller keeps
    # the month and the state must not carry half a ride (review 2026-11-10).
    for r in recs:
        if r["robbed_d"]:
            roads.note_robbery(state, pl["county"], d_ord)   # the roads' own tally (banditry's weekly step)
    old = state.get("town_reports") or {}
    reports = {}
    for sid, r in out.items():
        prev = old.get(sid) or {}
        prev_d = prev.get("render_d") if prev.get("mkey") != mkey else prev.get("prev_render_d")
        reports[sid] = {"day": int(d_ord), "by": r["head"], "mkey": mkey,
                        "render_d": int(r["delivered_d"]), "robbed_d": int(r["robbed_d"]),
                        # what he SAYS the place yielded: a skim is simply not in his account
                        "said_due_d": int(r["share_d"] - r["skim_d"]),
                        "prev_render_d": int(prev_d) if prev_d is not None else None}
    # places that have left the county keep no stale report
    state["town_reports"] = reports
    # 6-month per-town receipt roll (kept beside town_reports so town_reports preserves its exact 7 keys)
    rc_county = state.setdefault("town_receipts", {}).setdefault(pl["county"], {})
    for sid, r in out.items():
        hist = [h for h in (rc_county.get(sid) or []) if isinstance(h, dict) and h.get("mkey") != mkey]
        hist.append({"mkey": mkey, "day": int(d_ord), "by": r["head"], "name": r["name"],
                     "delivered_d": int(r["delivered_d"]), "robbed_d": int(r["robbed_d"]),
                     "said_due_d": int(r["share_d"] - r["skim_d"])})
        hist.sort(key=lambda h: (str(h.get("mkey") or ""), int(h.get("day") or 0)))
        rc_county[sid] = hist[-RECEIPT_HISTORY_MONTHS:]
    state["render_rides"] = {"mkey": mkey, "county": pl["county"], "day": int(d_ord),
                             "towns": {sid: {k: r[k] for k in ("name", "style", "head", "share_d",
                                                                 "robbed_d", "skim_d", "delivered_d",
                                                                 "outlaw")}
                                       for sid, r in out.items()}}
    return ride


def reported_skims(conn, state, title, ride, blob, d_ord):
    """What the steward's count makes of the reeves' skims, on the gate the graft line has always
    used (council_intel.steward_gate): {"tier": None | "low" | "mid" | "high", "named": [(sid,
    shown pence)]}. No steward: nothing. Low: he smells it and names nobody. Mid: the one who keeps
    back most, his sum rounded to the shilling. High: each, exactly. A dishonest steward
    under-reports through graft_reported_d as he does the county's graft."""
    skims = sorted(((sid, r) for sid, r in (ride.get("towns") or {}).items() if r.get("skim_d")),
                   key=lambda x: (-int(x[1]["skim_d"]), x[0]))
    pid = title.get("holder") or ""
    if not skims or not pid:
        return {"tier": None, "named": []}
    from db import council_intel as ci, graft
    gate = ci.steward_gate(conn, state, pid, title["id"], ci.month_key(d_ord))
    if gate is None:
        return {"tier": None, "named": []}
    if gate["tier"] == "low":
        return {"tier": "low", "named": []}
    c_true = graft.corruption_of(blob)
    named = []
    for sid, r in (skims[:1] if gate["tier"] == "mid" else skims):
        rep = int(ci.graft_reported_d(gate, c_true, int(r["skim_d"])) or 0)
        shown = int(round(rep / 12.0)) * 12 if gate["tier"] == "mid" else rep
        if shown > 0:
            named.append((sid, shown))
    if not named:
        return {"tier": "low", "named": []}
    return {"tier": gate["tier"], "named": named}


def ledger_lines(conn, state, title, r, blob, d_ord, fm):
    """The month's book notes for a county that rides (council_intel.drain_lines): a robbery is
    known (the reeve came in short and said so); a skim only as the steward would report it."""
    ride = r.get("ride") or {}
    towns = ride.get("towns") or {}
    out = []
    for sid in sorted(towns):
        t = towns[sid]
        if t.get("robbed_d"):
            out.append({"label": f"The {t['style'].lower()} of {t['name']} was robbed on the road "
                                 f"({fm.fmt_lsd(int(t['robbed_d']))} taken)", "amount": 0})
    rep = reported_skims(conn, state, title, ride, blob, d_ord)
    if rep["tier"] == "low":
        out.append({"label": "The reeves' accounts seem thin", "amount": 0})
    for sid, shown in rep["named"]:
        t = towns[sid]
        out.append({"label": f"The {t['style'].lower()} of {t['name']} keeps back "
                             f"{'about ' if rep['tier'] == 'mid' else ''}{fm.fmt_lsd(shown)}",
                    "amount": 0})
    return out


def _town_pieces_it_together(conn, deed_id, sid, head, minute):
    """Up to SKIM_KNOWN_MAX written souls of the head's own town learn of his skim ('evidence':
    the books do not add up), chosen by a stable hash of (soul, deed). Thin townsfolk are never
    given a deed (the Word does not run through them, on purpose): a town with no written soul
    keeps the skim as private as it ever was. Never raises."""
    try:
        import zlib
        from db import deeds, reeve_choosing
        souls = [c for c in reeve_choosing.written_souls(conn, sid) if c != head]
        souls.sort(key=lambda c: (zlib.crc32(f"{c}|{deed_id}".encode("utf-8")), c))
        chosen = souls[:SKIM_KNOWN_MAX]
        for c in chosen:
            deeds.learn(conn, c, deed_id, "evidence", minute, queue=False)
        return chosen       # the deterministic choice (cases C3: a replay names the same souls)
    except Exception as exc:
        print(f"[render-ride] the town did not piece the skim together ({sid}): {exc}")
    return []


def reeve_receipts(state, county_id=""):
    """6-month per-town Reeve receipt roll for Chancellor circuit_eyre & alibi cross-checks."""
    out, tr = {}, (state or {}).get("town_receipts") or {}
    for _cid, towns in sorted(({county_id: tr.get(county_id) or {}} if county_id else tr).items()):
        for sid, hist in sorted((towns or {}).items()):
            rows = [dict(h) for h in (hist or []) if isinstance(h, dict)]
            if rows:
                l = rows[-1]
                out[sid] = {"by": str(l.get("by") or ""), "name": str(l.get("name") or ""), "mkey": str(l.get("mkey") or ""),
                            "delivered_d": int(l.get("delivered_d") or 0), "robbed_d": int(l.get("robbed_d") or 0), "history": rows}
    if not out and (not county_id or ((state or {}).get("render_rides") or {}).get("county") == county_id):
        for sid, rep in sorted(((state or {}).get("town_reports") or {}).items()):
            if isinstance(rep, dict):
                rec = {"mkey": str(rep.get("mkey") or ""), "day": int(rep.get("day") or 0), "by": str(rep.get("by") or ""), "name": "",
                       "delivered_d": int(rep.get("render_d") or 0), "robbed_d": int(rep.get("robbed_d") or 0), "said_due_d": int(rep.get("said_due_d") or 0)}
                out[sid] = {**{k: rec[k] for k in ("by", "name", "mkey", "delivered_d", "robbed_d")}, "history": [rec]}
    return out


def _write_bandit_memory(conn, char_id, mid, summary, d_ord, minute, *, outlaw_cid="", deed_id=""):
    """Idempotent first-person MemoryNode on a robbed Reeve/Carter (Kuzu Law #10: all STRINGs non-null)."""
    if not (conn and char_id and mid and summary): return None
    try:
        if _fe()._one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": str(mid)}): return str(mid)
        import datetime as _dt
        from db.edge_memory_engine import ensure_memory_node_narrative_column
        ensure_memory_node_narrative_column(conn)
        conn.execute("CREATE (m:MemoryNode {id: $id, subjective_summary: $s, narrative: '', moments: '', memory_type: 'long_term', "
                     "current_date: $d, current_time: $tm, importance: 8, emotional_resonance: 8, deed_id: $did})",
                     {"id": str(mid), "s": str(summary).replace('"', "'")[:220], "d": _dt.date.fromordinal(max(1, int(d_ord or 1))),
                      "tm": int(minute) % 1440, "did": str(deed_id or "")})
        conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) CREATE (c)-[:HAS_MEMORY]->(m)", {"c": str(char_id), "m": str(mid)})
        if outlaw_cid:
            conn.execute("MATCH (m:MemoryNode {id: $m}), (o:Character {id: $o}) CREATE (m)-[:ABOUT_CHARACTER]->(o)", {"m": str(mid), "o": str(outlaw_cid)})
        return str(mid)
    except Exception as exc:
        print(f"[render-ride] bandit memory skipped ({mid}): {exc}"); return None


def has_bandit_memory(conn, char_id, mkey=""):
    if not (conn and char_id): return False
    try:
        for mid, dt in _fe()._rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) WHERE m.id STARTS WITH 'mem_rob_' RETURN m.id, m.current_date ORDER BY m.id", {"c": str(char_id)}):
            if not mkey or str(mkey) in str(mid or "") or (dt is not None and str(dt)[:7] == str(mkey)): return True
    except Exception: pass
    return False


def _lay_skim_trail(conn, deed_id, sid, t, title, d_ord, minute, known):
    """cases C3: the reeve's skim leaves a short render: the town paid `share - robbed`, the head
    delivered less. Fail-soft (case_trail is; the ledger lookup is guarded here)."""
    try:
        from db import case_trail, purse
        record = {"mode": "short_render", "entered": int(t.get("delivered_d") or 0),
                  "real": int(t.get("share_d") or 0) - int(t.get("robbed_d") or 0),
                  "short": int(t.get("skim_d") or 0), "known_by": list(known or ())}
        led = f"led|{(title or {}).get('id') or ''}|{int(d_ord)}|month"
        if (title or {}).get("id") and purse.ledger_exists(conn, led):
            record["ledger_ids"] = [led]
        case_trail.lay(conn, deed_id, "reeve_skim", place=sid, minute=minute,
                       means={"kind": "office", "id": sid}, record=record)
    except Exception as exc:
        print(f"[render-ride] skim trail skipped ({sid}): {exc}")


def after_commit(conn, state, title, r, blob, d_ord, fm):
    """The month is committed: record the deeds and send the steward's word. Each step guarded;
    every id is keyed on (place, month), so a replayed month adds nothing twice."""
    ride = r.get("ride") or {}
    towns = ride.get("towns") or {}
    if not towns:
        return
    from db import deeds
    mkey, county, lord = ride.get("mkey") or "", ride.get("county") or "", ride.get("lord") or ""
    fort = r.get("seat") or ""
    minute = int(d_ord) * 1440 + 6 * 60          # first light on account day
    rob_deeds, skim_deeds = {}, {}
    for sid in sorted(towns):
        t = towns[sid]
        if t.get("robbed_d") and t.get("outlaw") and t.get("head"):
            try:
                # It happened on the road, in the county: not in the town (so never "in the
                # place the lord stands", which no overnight deed may be).
                rob_deeds[sid] = deeds.record(
                    conn, "theft", t["outlaw"], victim_id=t["head"],
                    ref_id=f"render_{sid}_{mkey}", facts=[f"pence:{int(t['robbed_d'])}"],
                    origin="overnight", place_id=county, county_id=county, minute=minute,
                    deed_id=f"deed_theft_{t['outlaw']}_render_{sid}_{mkey}")
                # The man who was robbed saw who robbed him. The LORD does not learn it from
                # the steward's word below (review 2026-11-10: a deed_id on that word taught
                # him the outlaw's deed and name at a stroke): he hears a reeve was robbed, and
                # who did it is the reeve's to tell.
                if rob_deeds[sid]:
                    deeds.learn(conn, t["head"], rob_deeds[sid], "saw", minute, queue=False)
            except Exception as exc:
                print(f"[render-ride] robbery deed skipped ({sid}): {exc}")
        if t.get("robbed_d") and t.get("head"):
            _write_bandit_memory(
                conn, t["head"], f"mem_rob_render_{sid}_{mkey}",
                f"Outlaws waylaid me on the road from {t['name']} to the keep and took "
                f"{fm.fmt_lsd(int(t['robbed_d']))} of the month's render.",
                d_ord, minute, outlaw_cid=t.get("outlaw") or "", deed_id=rob_deeds.get(sid) or "")
        if t.get("skim_d") and t.get("head"):
            try:
                skim_deeds[sid] = deeds.record(
                    conn, "embezzlement", t["head"], victim_id=lord,
                    ref_id=f"settlement_{sid}", facts=[f"pence:{int(t['skim_d'])}"],
                    origin="overnight", place_id=sid, county_id=county, minute=minute,
                    deed_id=f"deed_embezzlement_{t['head']}_{sid}_{mkey}")
                if skim_deeds[sid]:
                    known = _town_pieces_it_together(conn, skim_deeds[sid], sid, t["head"], minute)
                    _lay_skim_trail(conn, skim_deeds[sid], sid, t, title, d_ord, minute, known)
            except Exception as exc:
                print(f"[render-ride] skim deed skipped ({sid}): {exc}")
    if not fort:
        return
    # WORD, NOT TOASTS: the steward tells the lord (or writes, if he is from home). A skim his
    # count can name carries its deed_id: the telling teaches the lord that reeve's deed, so he
    # may press it (word.send_word). A robbery carries none (see above).
    try:
        from db import word
        steward = word.steward_of(conn, fort)
        # THE OPENING PACE (db/opening_pace.py): the January account strikes on day 1, but its
        # news is the steward's to bring from day 2, 09:00 - a crooked reeve's word on day 1 was
        # a second skim beside the opening hook's (user 11-29). A no-op on every later ride.
        at = _news_minute(d_ord)
        until = (int(d_ord) + 10) * 1440
        for sid in sorted(towns):
            t = towns[sid]
            if t.get("robbed_d") and t.get("head"):
                word.send_word(
                    conn,
                    facts=[f"{word.tok(t['head'])}, {t['style'].lower()} of {t['name']}, was robbed "
                           f"on the road to the keep with the month's render: "
                           f"{fm.fmt_lsd(int(t['robbed_d']))} of it was taken."],
                    subjects=[t["head"]], origin_id=fort, scope=word.HOUSEHOLD,
                    kind="render_robbed", bearer=steward, at_minute=at, until=until)
        rep = reported_skims(conn, state, title, ride, blob, d_ord)
        for sid, shown in rep["named"]:
            t = towns[sid]
            word.send_word(
                conn,
                facts=[f"By the steward's count of the month's render, {word.tok(t['head'])}, "
                       f"{t['style'].lower()} of {t['name']}, kept back "
                       f"{'about ' if rep['tier'] == 'mid' else ''}{fm.fmt_lsd(shown)} of what "
                       f"{t['name']} owed."],
                subjects=[t["head"]], origin_id=fort, scope=word.HOUSEHOLD,
                kind="render_kept_back", bearer=steward, at_minute=at, until=until,
                deed_id=skim_deeds.get(sid) or None)
    except Exception as exc:
        print(f"[render-ride] word skipped ({county}): {exc}")


def _news_minute(d_ord):
    """The minute a ride's morning words are dated: 08:00 of the ride day, but never before the
    opening pace lets the account's news out (day 2, 09:00; opening_pace.anchor)."""
    at = int(d_ord) * 1440 + 8 * 60
    try:
        from db import opening_pace
        return opening_pace.anchor(at)
    except Exception as exc:
        print(f"[render-ride] opening pace unread: {exc}")
        return at


def digest_facts(conn, state, d_ord, fm):
    """(facts, word event ids) for the steward's evening account when the lord was away from his
    keep on render day (render_day.digest_pass -> bearer.render_digest_letter). Second-hand and
    thinner than hearing the reeves himself: who came and what reached the chest, who was
    missing, and the morning's own household words (a robbery, a reported skim) FOLDED IN - the
    steward never reports the same thing twice. No figure the lord would have seen for himself.
    ([], []) when today was not a ride. Names are rendered true (the writer is inside the news)."""
    from db import word
    rides = (state or {}).get("render_rides") or {}
    if rides.get("day") != int(d_ord):
        return [], []
    facts = []
    came, missing = [], []
    for sid, t in sorted((rides.get("towns") or {}).items()):
        if not t.get("head"):
            missing.append(f"The {t['style'].lower()} of {t['name']} had no head to ride with its render.")
            continue
        came.append(f"{word.tok(t['head'])}, {t['style'].lower()} of {t['name']}, brought "
                    f"{fm.fmt_lsd(int(t['delivered_d']))} to the keep.")
    if came:
        facts.append("The lord was not at the keep on render day; the heads of his towns came and stood in the "
                     "hall, and went home at evening without being heard. What each brought to the "
                     "keep, as the steward counted it:")
        facts.extend(came)
    facts.extend(missing)
    try:
        # A town of his that changed notably (houses burnt or fallen, new houses, a camp on the green):
        # one plain fact line, by the steward's account and never a toast (town_growth.news_lines)
        from db import town_growth
        for sid, t in sorted((rides.get("towns") or {}).items()):
            facts.extend(town_growth.news_lines(state, sid, t.get("name") or "", d_ord))
    except Exception as exc:
        print(f"[render-ride] town growth news skipped: {exc}")
    ev_ids = []
    at = _news_minute(d_ord)          # the minute the morning words were dated (render_ride above)
    try:
        for ev_id, det, w in word._open_items(conn):
            if w.get("kind") in ("render_robbed", "render_kept_back")                     and int(det.get("news_at") or 0) == at:
                facts.extend(w.get("facts") or [])
                ev_ids.append(ev_id)
    except Exception as exc:
        print(f"[render-ride] digest word fold skipped: {exc}")
    return [word.render(conn, f) for f in facts], ev_ids


def fold_words(conn, ev_ids):
    """The morning words now carried by the digest letter are delivered (so nobody tells the lord
    again). The letter's own reading teaches a skim's deed (word.on_letter_read)."""
    from db import word
    for ev_id in ev_ids:
        try:
            word._set_state(conn, ev_id, "delivered", by="steward_digest")
        except Exception as exc:
            print(f"[render-ride] fold of {ev_id} skipped: {exc}")


def riding_heads(state):
    """{head cid: place id} of the month's ride in the finance state (render_day's cast)."""
    rides = (state or {}).get("render_rides") or {}
    return {t["head"]: sid for sid, t in sorted((rides.get("towns") or {}).items())
            if t.get("head")}


def reeve_lines(conn, npc_cid):
    """<= 2 fact lines for the head of a place whose render rides: what he brought to the keep at
    the last account day, and whether he was robbed of any on the road. DATA for his talk, never
    speech. His own skim is not said here: a doer already knows his own deed."""
    try:
        fe = _fe()
        from db import finance_model as fm
        state = fe._load_state(conn)
        rides = state.get("render_rides") or {}
        reports = state.get("town_reports") or {}
        for sid, t in sorted((rides.get("towns") or {}).items()):
            if t.get("head") != npc_cid:
                continue
            line = (f"At the last account day you brought the render of {t['name']} to the lord's "
                    f"keep: {fm.fmt_lsd(int(t['delivered_d']))}.")
            prev = (reports.get(sid) or {}).get("prev_render_d")
            if prev is not None:
                line += f" The month before it was {fm.fmt_lsd(int(prev))}."
            lines = [line]
            if t.get("robbed_d"):
                lines.append(f"Outlaws robbed you on the road to the keep that day and took "
                             f"{fm.fmt_lsd(int(t['robbed_d']))} of the render you carried.")
            try:
                from db import town_growth
                lines.extend(town_growth.news_lines(state, sid, t.get("name") or "", int(rides.get("day") or 0)))
            except Exception as exc:
                print(f"[render-ride] town growth news skipped: {exc}")
            return lines
    except Exception as exc:
        print(f"[render-ride] reeve lines skipped: {exc}")
    return []


def _enclosing_place(conn, node_id):
    """The Settlement or Village `node_id` is or stands inside, or ''."""
    if not node_id:
        return ""
    fe = _fe()
    cur = str(node_id)
    for _ in range(4):
        row = fe._one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.type", {"id": cur})
        if not row:
            return ""
        lid, ltype = row[0] or "", row[1] or ""
        if ltype in ("Settlement", "Village"):
            return lid
        if ltype not in ("Room", "Structure"):
            return ""
        prow = fe._one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $id}) "
            "RETURN p.id ORDER BY p.id LIMIT 1",
            {"id": lid},
        )
        if not prow or not prow[0]:
            return ""
        cur = prow[0]
    return ""


def _county_folk_d(conn, county):
    """What the county's commons hold (econ county row `folk_d`), from the live econ state else the
    saved one; None when the county has no econ row (finance_engine._folk_take pays nothing then,
    and the eyes do not guess)."""
    import json
    fe = _fe()
    from db import econ
    row = None
    if econ._LIVE:
        live_ec = econ.live_get(conn, "econ")
        if isinstance(live_ec, dict):
            row = (live_ec.get("counties") or {}).get(county)
    if row is None:
        erow = fe._one(conn, "MATCH (g:GameState) RETURN g.econ_state")
        if erow and erow[0]:
            row = ((json.loads(erow[0]) or {}).get("counties") or {}).get(county)
    if not isinstance(row, dict):
        return None
    return int(row.get("folk_d") or 0)


def live_town_figures(conn, lord_cid, settlement_id, state=None):
    """The true report-shaped figures of `settlement_id` from the live world at the lord's visit
    (what his own eyes see: its share of the county's monthly coin render owed, before any road
    robbery or reeve's skim), or None when `settlement_id` is not in the lord's county."""
    if not lord_cid or not settlement_id:
        return None
    import json
    fe = _fe()
    from db import clergy_gen, econ, finance_model as fm, finance_policy as fpol, finance_sweep as fsw
    crow = fe._one(
        conn,
        "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {id: $sid}) "
        "RETURN co.id, co.blob, co.x, co.y ORDER BY co.id LIMIT 1",
        {"sid": settlement_id},
    )
    if not crow or not crow[0]:
        return None
    county, cap_blob, cap_x, cap_y = crow[0], crow[1], crow[2], crow[3]
    seat_c = seat_county(conn, lord_cid)
    trows = fe._rows(
        conn,
        "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(:LocationNode {id: $c}) "
        "OPTIONAL MATCH (h:Character)-[:HOLDS_TITLE]->(t) "
        "RETURN t.id, t.name, t.tier, h.id, h.roles ORDER BY t.id, h.id",
        {"c": county},
    )
    tid, tname, ttier, holder, is_player = "", county, "Count", "", False
    for r in trows:
        if not tid:
            tid, tname, ttier = r[0] or "", r[1] or r[0] or "", r[2] or "Count"
        if r[3] and not holder:
            holder = r[3]
            is_player = "Player" in [str(x) for x in (r[4] or [])]
    if county != seat_c and holder != lord_cid:
        return None

    prows = fe._rows(
        conn,
        "MATCH (co:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Settlement' OR s.type = 'Village' "
        "RETURN s.id, s.name, s.type, s.blob ORDER BY s.id",
        {"c": county},
    )
    if not prows:
        return None
    places = [(r[0], r[1] or "", r[2], clergy_gen._blob(r[3])) for r in prows]
    target_idx = next((i for i, p in enumerate(places) if p[0] == settlement_id), None)
    if target_idx is None:
        return None

    if state is None:
        state = fe._load_state(conn)
    today_ord, today = econ.world_date(conn)

    drow = {
        "county": county,
        "blob": cap_blob,
        "Settlement": sum(1 for p in places if p[2] == "Settlement"),
        "Village": sum(1 for p in places if p[2] == "Village"),
    }
    blob = fsw._blob(drow)
    adders, mine_add = fsw.render_adders_split(conn, blob, drow["Village"], county) if tid else (0, 0)
    sm = float(blob.get("survey_mult") or 1.0) if blob else 1.0

    ptid = tid
    h_cid = holder or lord_cid
    if h_cid:
        held = fe._rows(
            conn,
            "MATCH (:Character {id: $h})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id, t.tier ORDER BY t.id",
            {"h": h_cid},
        )
        if held:
            top = max(held, key=lambda x: (fe._TIER_ORDER.get(x[1], 0), x[0]))
            ptid = top[0] or ptid

    rate = (state.get("tax") or {}).get(tid, "customary") if tid else "customary"
    snap_stw = int(((state.get("steward") or {}).get(tid) or {}).get("stw") or 8) if tid else 8
    stw = fpol.focus_steward_stat(state, ptid, snap_stw) if ptid else snap_stw

    xy = None
    if econ._LIVE:
        live_ec = econ.live_get(conn, "econ")
        if isinstance(live_ec, dict):
            xy = ((live_ec.get("counties") or {}).get(county) or {}).get("xy")
    if xy is None:
        try:
            erow = fe._one(conn, "MATCH (g:GameState) RETURN g.econ_state")
            if erow and erow[0]:
                xy = (((json.loads(erow[0]) or {}).get("counties") or {}).get(county) or {}).get("xy")
        except Exception:
            xy = None
    if xy is None and cap_x is not None and cap_y is not None:
        xy = [float(cap_x), float(cap_y)]

    total, coin, _kind, _harvest = fe._render_month(
        tid or county, drow, today.year, today.month, rate, stw,
        base_add=adders, xy=xy, survey_mult=sm, mine_add=mine_add,
    )
    base_surv = fe._render_base_surveyed(drow, adders, mine_add, sm)
    if ptid:
        share = fpol.focus_coin_share(state, ptid)
        if share != fm.COIN_SHARE:
            coin = int(round(total * share))
    land_frac = max(0.0, min(1.0, fe._render_base(drow) * sm / base_surv)) if base_surv > 0 else 0.0
    t_dict = {
        "id": tid, "name": tname, "tier": ttier,
        "holder": h_cid, "is_player": bool(is_player or holder == lord_cid),
    }
    weights, farm_ms, principal_idx = _place_weights(conn, places, fe, fm, drow)
    if tid:
        total, coin = fe._people_and_governor_mult(conn, t_dict, county, total, coin, land_frac=land_frac)
        coin, _drain = fsw.drain(state, tid, county, blob, coin, today_ord, ride=(county == seat_c))
        # THE COMMONS PAY WHAT THEY HOLD (finance_engine._run_month, review-fix B1): the render the
        # reeves gather is capped at the county's folk_d (the mine's share excepted). The eyes see
        # the same cap, else a county the folk cannot pay would show every honest reeve short.
        try:
            _mine_frac = (max(0.0, min(1.0, float(mine_add) / base_surv))
                          if mine_add > 0 and base_surv > 0 else 0.0)
            _mine_d = int(round(coin * _mine_frac)) if _mine_frac > 0 else 0
            _due_d = max(0, int(coin) - _mine_d)
            # THE FARM OF THE RENDER, as finance_engine asks it of the folk: the same bill
            _due_d = farm_due({"towns": [{"w": w_, "farm_m": f_} for w_, f_ in zip(weights, farm_ms)]},
                              _due_d)
            _folk_d = _county_folk_d(conn, county)
            if _folk_d is not None:
                coin = _mine_d + min(_due_d, max(0, int(_folk_d)))
        except Exception as exc:
            print(f"[render-ride] the commons' purse unread ({county}): {exc}")

    carried_d = max(0, int(coin))
    shares = month_shares(carried_d, weights, farm_ms, principal_idx)
    return {"render_d": int(shares[target_idx]), "robbed_d": 0, "prev_render_d": None}


def _place_weights(conn, places, fe, fm, drow):
    """(weights, farm_ms, principal_idx) of the county's places in `places` order: the render
    weights the ride plan uses, each place's monthly farm, and the seat's index."""
    towns_only = [p for p in places if p[2] == "Settlement"]
    principal_sid = next((p[0] for p in towns_only if p[3].get("seat")), None)
    if principal_sid is None:
        principal_sid = (towns_only or places)[0][0]
    rich = fe._county_wealth_mult(drow) >= fm.CITY_WEALTH_MULT_MIN
    weights, farm_ms = [], []
    principal_idx = 0
    for idx, (p_sid, _pname, stype, pblob) in enumerate(places):
        if p_sid == principal_sid:
            w = float((fm.RENDER_CITY_M if rich else fm.RENDER_TOWN_M) + fm.RENDER_COUNTY_BASE_M)
            principal_idx = idx
        elif stype == "Settlement":
            w = fm.RENDER_TOWN_M * 0.5
        else:
            w = float(fm.RENDER_VILLAGE_M)
        weights.append(w)
        try:
            from db import town_liberties
            farm_ms.append(int(town_liberties.farm_month_of_blob(pblob)))
        except Exception:
            farm_ms.append(0)
    return weights, farm_ms, principal_idx


def record_town_seen(conn, lord_cid, node_id):
    """When the lord arrives to stand in a Settlement or Village of his own county, record what his
    own eyes see in finance state['town_seen'][settlement_id] = {'day': <ordinal>, 'figures': {...}}
    (Living Towns 7b). Returns the stored entry, or None when `node_id` is not one of his towns."""
    if not conn or not lord_cid or not node_id:
        return None
    sid = _enclosing_place(conn, node_id)
    if not sid:
        return None
    fe = _fe()
    from db import econ
    state = fe._load_state(conn)
    figs = live_town_figures(conn, lord_cid, sid, state=state)
    if figs is None:
        return None
    today_ord, _today = econ.world_date(conn)
    seen = state.setdefault("town_seen", {})
    old = seen.get(sid)
    if isinstance(old, dict) and int(old.get("day") or 0) > int(today_ord):
        return old
    # WHO saw it and in WHICH month: an heir's Towns book does not claim his dead predecessor's
    # visit as his own eyes', and the book compares the sight only with the account of the same
    # month (a different harvest, tax or unrest is not a crooked reeve) - review 2026-11-12.
    entry = {"day": int(today_ord), "figures": figs, "lord": lord_cid,
             "mkey": f"{_today.year:04d}-{_today.month:02d}"}
    seen[sid] = entry
    fe._save_state(conn, state)
    return entry
