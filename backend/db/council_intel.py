"""
council_intel.py - your OWN realm through your council (scarcity v2.11, user 10-24).

Until now a lord's own titles were "natural REAL": every number of his own
counties was his, whatever his officers could do. The user's rule: "how much he
knows should depend on the skills of the council". So the three facts a lord
cannot read off his own fields - how far his reeves rob him, how bold the
outlaws are, what lies hidden in his own household - come to him through the
officer of that seat, in WORDS, as sharp as the officer is able:

  STEWARD (stewardship)  corruption of each held county, as a band word:
        low   a vague word (the accounts seem thin), sometimes a band off
        mid   the band and which way it is going
        high  the band, the trend, and WHICH county is worst
     A DISHONEST steward (the roll finance_audit keeps on the steward snapshot)
     reports the graft he shares in a band LOWER. No steward seated: nothing
     but what the folk say (a rumour from 45, as realm_facts already has them
     talk) - the band is null.
  MARSHAL (martial)      banditry of each county: the band and its trend; the
     exact number only at high martial. No marshal: the band as it stood a
     month ago (what is heard on the road), no trend.
  SPYMASTER (intrigue)   what is hidden at home: which county's chain takes
     most and roughly how much a month, the steward he has caught skimming
     (a NAMED CULPRIT: the next audit is likelier to find him - finance_audit
     reads culprit_of), and the claimants against the lord's titles (CLAIM_ON
     on them) he has found. Found, not known: each is a keyed roll of his
     intrigue, MADE ONCE A MONTH and remembered.
  Unrest stays a band word everywhere (UNREST_FLOORS), with its trend; no
  officer gates it (the chaplain hears the folk), but no number leaves.

EVERYTHING IS KEYED. A skill threshold is nudged by a keyed die and a low
steward's error by another, both per (officer, month): a word does not flicker
between two refreshes of the book, and a replayed month says the same thing.
Nothing here uses a random source.

Food, stocks, prices and works are NOT here: they stay exact (his own barns and
walls).

STATE: finance_state["intel"] = {"mk": month key last stepped,
    "road": {county: [last month, this month]},
    "corr": {county: [last month, this month]},
    "unrest": {title: [last month, this month]},
    "culprit": {title: {"cid", "mk"}},
    "claims": {"claimant|title": {"cid", "tid", "kind", "mk"}}}
daily_step is its one writer (a month rolls over once: a replayed day is a
no-op); every view here is a pure read.
"""
import datetime
import json
import zlib

# ---- bands: (floor, key). Keys, never prose - the UI words them. -------------
CORR_FLOORS = ((0, "clean"), (20, "some"), (40, "heavy"), (60, "rotten"))
ROAD_FLOORS = ((0, "quiet"), (15, "uneasy"), (30, "lawless"), (50, "overrun"))
UNREST_FLOORS = ((0, "quiet"), (50, "grumbling"), (70, "thieving"), (85, "riot"))
TAKE_FLOORS = ((0, "trifle"), (60, "modest"), (240, "heavy"), (960, "ruinous"))  # pence a month

# ---- skill thresholds (0-20 scale; scarcity v2.11) --------------------------
STW_MID, STW_HIGH = 6, 14          # stewardship: vague below MID, "worst county" from HIGH
MARSHAL_HIGH = 14                  # martial from which the exact banditry number is told
SPY_MIN = 6                        # intrigue below this finds nothing at home
LOW_ERR = 0.25                     # a low steward is a band off, each way (so 1 in 2 in all)
TREND_DEAD = 2                     # a monthly move under this many points is "steady"
RUMOUR_SUSPECT, RUMOUR_RIFE = 45, 60   # what the folk say with no steward (realm_facts.py)
CULPRIT_BASE, CULPRIT_SLOPE = 0.06, 0.025   # slow-burn monthly chance Spymaster names a skimming officer
CULPRIT_OPP_SLOPE = 0.015                   # opposed by the corrupt officer's Intrigue
CULPRIT_MIN, CULPRIT_MAX = 0.03, 0.45
LEAK_WHISPER_MULT = 2.2                     # early zero-oracle leak notice before naming culprit
CLAIM_BASE, CLAIM_SLOPE = 0.20, 0.03        # monthly chance he finds one claimant of the lord's titles
CLAIM_MIN, CLAIM_MAX = 0.10, 0.80
# midpoint of each corruption band: what a steward who plays the graft down reports
_CORR_MID = (8, 30, 50, 70)


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


# ---------------------------------------------------------------------------
# Small pure readers
# ---------------------------------------------------------------------------

def band_index(value, floors):
    v = int(value or 0)
    idx = 0
    for i, (floor, _k) in enumerate(floors):
        if v >= floor:
            idx = i
    return idx


def band_key(value, floors):
    return floors[band_index(value, floors)][1]


def unrest_band(value):
    """The band KEY of a county's temper (quiet / grumbling / thieving / riot)."""
    return band_key(value, UNREST_FLOORS)


def trend_of(cur, prev, dead=TREND_DEAD):
    """-1 falling / 0 steady / +1 rising, between last month's reading and this."""
    if prev is None or cur is None:
        return 0
    d = int(cur) - int(prev)
    return 1 if d > dead else -1 if d < -dead else 0


def month_key(day_ord):
    d = datetime.date.fromordinal(int(day_ord))
    return d.year * 12 + d.month


def tier_of(skill, key, mid, high):
    """"low" / "mid" / "high" for a skill against its two thresholds, each nudged
    one point either way by a keyed die (per officer and month)."""
    h = h01(key)
    eff = int(skill) + (-1 if h < 1.0 / 3 else 1 if h > 2.0 / 3 else 0)
    return "low" if eff < mid else "high" if eff >= high else "mid"


def _fe():
    from db import finance_engine
    return finance_engine


def _om():
    from db import officer_missions
    return officer_missions


def _rows(conn, q, p=None):
    return _fe()._rows(conn, q, p)


def _player_id(conn):
    return _om()._player_id(conn)


def today_ord(conn):
    return _om()._today(conn)


# ---------------------------------------------------------------------------
# The officers
# ---------------------------------------------------------------------------

def steward_gate(conn, state, pid, title_id, mk):
    """The seated steward's gate for one title, or None (nobody keeps the books:
    no steward seated, or the lord is his own steward). {"cid", "skill", "tier",
    "dishonest"}; `dishonest` reads the honesty finance_audit rolled for THIS man."""
    cid = _om().seat_holder(conn, pid, "steward")
    if not cid or cid == pid:
        return None
    stw = int(_fe().stewardship_of(conn, cid))
    snap = (state.get("steward") or {}).get(title_id) or {}
    return {"cid": cid, "skill": stw,
            "tier": tier_of(stw, f"stw_tier|{cid}|{mk}", STW_MID, STW_HIGH),
            "dishonest": snap.get("honest") is False and snap.get("honest_cid") == cid}


def marshal_gate(conn, pid, mk):
    """{"cid", "skill", "exact"} of the seated marshal, or None."""
    cid = _om().seat_holder(conn, pid, "marshal")
    if not cid:
        return None
    mar = int(_om()._skill(conn, cid, "martial"))
    return {"cid": cid, "skill": mar,
            "exact": tier_of(mar, f"mar_tier|{cid}|{mk}", MARSHAL_HIGH, MARSHAL_HIGH) == "high"}


# ---------------------------------------------------------------------------
# Corruption (the steward's books)
# ---------------------------------------------------------------------------

def corruption_reading(gate, c_true, county_id, mk, worst=False):
    """One county's corruption as the steward reports it, or None with no
    steward. {"band": key, "vague": bool, "trend_hint": None (set by the caller),
    "worst": bool}. A dishonest steward is a band lower; a low one sometimes a
    band off (keyed on the county and month)."""
    if gate is None:
        return None
    idx = band_index(c_true, CORR_FLOORS)
    rep = idx - 1 if (gate["dishonest"] and idx > 0) else idx
    top = len(CORR_FLOORS) - 1
    vague = gate["tier"] == "low"
    if vague:
        h = h01(f"corr_off|{gate['cid']}|{county_id}|{mk}")
        if h < LOW_ERR and rep > 0:
            rep -= 1
        elif h > 1.0 - LOW_ERR and rep < top:
            rep += 1
    return {"band": CORR_FLOORS[rep][1], "vague": vague,
            "worst": bool(worst and gate["tier"] == "high")}


def rumour_of(c_true):
    """What the folk say of the reeves with no steward to tell him: None, "suspect"
    (45+) or "rife" (60+) - the thresholds realm_facts already has the folk talk at."""
    c = int(c_true or 0)
    return "rife" if c >= RUMOUR_RIFE else "suspect" if c >= RUMOUR_SUSPECT else None


def graft_reported_d(gate, c_true, true_d):
    """The pence of graft a steward puts in the book (finance_engine's render
    lines): None with no steward, 0 for a low steward (he gives a word, no sum),
    else the true sum - cut to the lower band's midpoint when he is dishonest."""
    if gate is None:
        return None
    if gate["tier"] == "low":
        return 0
    idx = band_index(c_true, CORR_FLOORS)
    if gate["dishonest"] and idx > 0 and c_true > 0:
        return int(round(int(true_d) * min(1.0, _CORR_MID[idx - 1] / float(c_true))))
    return int(true_d)


def drain_split(info):
    """The render's loss split into {"roads", "grumbling", "graft"} pence that sum to
    info["lost"] (finance_sweep.drain's info): each in proportion to its own multiplier's
    cut, since the three are combined under a floor and none is the whole story."""
    lost = int(info.get("lost") or 0)
    raw = {"roads": max(0.0, 1.0 - float(info.get("banditry_mult", 1.0))),
           "grumbling": max(0.0, 1.0 - float(info.get("unrest_mult", 1.0))),
           "graft": max(0.0, 1.0 - float(info.get("graft_mult", 1.0)))}
    tot = sum(raw.values())
    out = {k: 0 for k in raw}
    if lost <= 0 or tot <= 0:
        return out
    for k in raw:
        out[k] = int(round(lost * raw[k] / tot))
    fix = lost - sum(out.values())            # the rounding goes to the biggest cut
    out[max(raw, key=lambda k: (raw[k], k))] += fix
    return out


def drain_lines(conn, state, title, r, blob, d_ord, fm):
    """The month's loss line(s) for the ledger (finance_engine step 3): roads and
    grumbling as before, and the graft only as the steward would report it
    (graft_reported_d). Lines are ledger labels with an informational 0 amount."""
    from db import graft
    # A county whose render RIDES (db/render_ride.py) has no statistical roads or graft cut: its
    # robberies and its reeves' skims are events with names, noted here whatever the drain lost.
    ride_lines = []
    if r.get("ride"):
        from db import render_ride
        ride_lines = render_ride.ledger_lines(conn, state, title, r, blob, d_ord, fm)
    info = r.get("drain") or {}
    if not info.get("lost"):
        return ride_lines
    sp = drain_split(info)
    out = list(ride_lines)
    if sp["roads"]:
        out.append({"label": f"Lost to the roads ({fm.fmt_lsd(sp['roads'])} not rendered)",
                    "amount": 0})
    if sp["grumbling"]:
        out.append({"label": f"Lost to the grumbling ({fm.fmt_lsd(sp['grumbling'])} not rendered)",
                    "amount": 0})
    pid = title.get("holder") or ""
    c_true = graft.corruption_of(blob)
    gate = steward_gate(conn, state, pid, title["id"], month_key(d_ord)) if pid else None
    rep = graft_reported_d(gate, c_true, sp["graft"])
    if rep is None or not sp["graft"]:
        return out                              # no steward: the folk's talk, not the book
    if gate["tier"] == "low":
        out.append({"label": "The reeves' accounts seem thin", "amount": 0})
    else:
        shown = int(round(rep / 12.0)) * 12 if gate["tier"] == "mid" else rep
        out.append({"label": f"The reeves keep back {'about ' if gate['tier'] == 'mid' else ''}"
                             f"{fm.fmt_lsd(shown)}", "amount": 0})
    return out


# ---------------------------------------------------------------------------
# Banditry (the marshal's roads)
# ---------------------------------------------------------------------------

def road_reading(gate, b_true, b_prev, trend):
    """One county's roads as the marshal tells them. With a marshal: the band and
    its trend (the exact number only at high martial). Without: the band as it
    stood a month ago, no trend. {"band", "trend", "exact", "stale"}"""
    if gate is not None:
        return {"band": band_key(b_true, ROAD_FLOORS), "trend": int(trend or 0),
                "exact": int(b_true) if gate["exact"] else None, "stale": False}
    return {"band": band_key(b_true if b_prev is None else b_prev, ROAD_FLOORS),
            "trend": None, "exact": None, "stale": True}


def leg_fields(conn, pid, banditry, key):
    """The travel planner's reading of a leg's road-law (travel_api): {"banditry": the
    number only at high martial else None, "banditry_band": key or None}. A marshal
    tells the band as it is; with none the band is what is HEARD - one band off now
    and then, keyed on the leg and the month. None in = null out (a world with no
    banditry yet)."""
    if banditry is None:
        return {"banditry": None, "banditry_band": None}
    mk = month_key(today_ord(conn))
    gate = marshal_gate(conn, pid, mk) if pid else None
    if gate is not None:
        return {"banditry": int(banditry) if gate["exact"] else None,
                "banditry_band": band_key(banditry, ROAD_FLOORS)}
    idx = band_index(banditry, ROAD_FLOORS)
    h = h01(f"heard|{pid}|{key}|{mk}")
    if h < LOW_ERR and idx > 0:
        idx -= 1
    elif h > 1.0 - LOW_ERR and idx < len(ROAD_FLOORS) - 1:
        idx += 1
    return {"banditry": None, "banditry_band": ROAD_FLOORS[idx][1]}


def gate_roads(rows, readings):
    """Rewrite finance_roads.view's county rows in place so no exact figure leaves
    that the marshal has not earned: `banditry` / `baseline` / `render_mult` are
    None unless the reading is exact; `band`, `trend`, `stale` are added."""
    for row in rows or []:
        rd = readings.get(row.get("county_id"))
        if rd is None:
            continue
        row["band"], row["trend"], row["stale"] = rd["band"], rd["trend"], rd["stale"]
        if rd["exact"] is None:
            row["banditry"] = None
            row["baseline"] = None
            row["render_mult"] = None
    return rows


# ---------------------------------------------------------------------------
# The month's step (the one writer) - snapshots and the spymaster's finds
# ---------------------------------------------------------------------------

def _held(conn, pid):
    """[(title id, county id, blob dict)] for every Count title the lord holds."""
    out, seen = [], set()
    if not pid:
        return out
    for tid, cid, raw in _rows(
            conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'})"
                  "-[:CAPITAL_LOCATION]->(l:LocationNode) RETURN t.id, l.id, l.blob "
                  "ORDER BY t.id", {"p": pid}):
        if (tid, cid) in seen:                  # one row per title and county, however the graph repeats it
            continue
        seen.add((tid, cid))
        try:
            blob = json.loads(raw or "{}") or {}
        except (TypeError, ValueError):
            blob = {}
        out.append((tid, cid, blob))
    return out


def _shift(slot, key, now):
    """[last month, this month] -> [this month's old reading, now]."""
    old = slot.get(key)
    slot[key] = [int(old[1]) if old else int(now), int(now)]


def claims_against(conn, pid, day_ord):
    """[(claimant cid, title id, kind)] - live CLAIM_ON edges on titles the lord holds,
    held by anyone but himself and living. Sorted."""
    out = []
    for cl, tid, kind, exp in _rows(
            conn, "MATCH (x:Character)-[e:CLAIM_ON]->(t:TitleNode)<-[:HOLDS_TITLE]-(p:Character {id: $p}) "
                  "WHERE x.id <> $p AND coalesce(x.is_dead, false) = false "
                  "RETURN x.id, t.id, e.kind, e.expires_day ORDER BY x.id, t.id", {"p": pid}):
        if exp is not None and int(exp) < int(day_ord):
            continue
        out.append((cl, tid, kind or ""))
    return out


def daily_step(conn, state, day_ord):
    """Once a month: shift the readings (this month becomes last month's), then the
    spymaster at home makes his finds. A monotonic month key: a replayed day is a
    no-op. Mutates `state`; the caller saves it."""
    mk = month_key(day_ord)
    it = state.setdefault("intel", {})
    if int(it.get("mk") or 0) >= mk:
        return
    pid = _player_id(conn)
    held = _held(conn, pid)
    from db import graft, finance_roads as fr
    road, corr, unrest = (it.setdefault("road", {}), it.setdefault("corr", {}),
                          it.setdefault("unrest", {}))
    for tid, cid, blob in held:
        _shift(road, cid, fr.banditry_of(blob))
        _shift(corr, cid, graft.corruption_of(blob))
        _shift(unrest, tid, int((state.get("unrest") or {}).get(tid, 0)))
    try:
        _spy_finds(conn, state, it, pid, held, day_ord, mk)
    except Exception as exc:
        print(f"[intel] the spymaster's finds skipped: {exc}")
    it["mk"] = mk


def culprit_chance(spy_intr, officer_intr=8):
    """Monthly Spymaster chance to unmask a skimming officer, opposed by officer Intrigue."""
    return _clamp(CULPRIT_BASE + CULPRIT_SLOPE * (int(spy_intr) - 6)
                  - CULPRIT_OPP_SLOPE * max(0, int(officer_intr) - 6), CULPRIT_MIN, CULPRIT_MAX)


def _spy_finds(conn, state, it, pid, held, day_ord, mk):
    om = _om()
    spy, seated, seated_mar = (om.seat_holder(conn, pid, r) for r in ("spymaster", "steward", "marshal"))
    culprit, cul_mar, leaks, claims = (it.setdefault(k, {}) for k in ("culprit", "culprit_marshal", "leaks", "claims"))
    for tid in sorted(culprit):
        if culprit[tid].get("cid") != seated: culprit.pop(tid)
    for tid in sorted(cul_mar):
        if cul_mar[tid].get("cid") != seated_mar: cul_mar.pop(tid)
    live = {f"{c}|{t}" for c, t, _k in claims_against(conn, pid, day_ord)}
    for key in sorted(claims):
        if key not in live: claims.pop(key)
    targets = []
    for tid, cid, _b in held:
        snap = (state.get("steward") or {}).get(tid) or {}
        sc = snap.get("cid") or ""
        if sc and sc == seated and sc != pid and snap.get("honest") is False and snap.get("honest_cid") == sc:
            targets.append((tid, cid, "steward", sc, "renders", culprit, f"treasury_{tid}"))
    for tid, msnap in sorted((state.get("marshal") or {}).items()):
        mc = (msnap or {}).get("cid") or ""
        if mc and mc == seated_mar and mc != pid and msnap.get("honest") is False and msnap.get("honest_cid") == mc:
            cid = next((c for t_, c, _b in held if t_ == tid), held[0][1] if held else "")
            targets.append((tid, cid, "marshal", mc, "garrison_payroll", cul_mar, f"garrison_{tid}"))
    active_lks = {f"{t[0]}|{t[4]}" for t in targets}
    for lk in sorted(leaks):
        if lk not in active_lks: leaks.pop(lk)
    if not spy or not om.on_duty(state, spy, day_ord): return
    intr = int(om._skill(conn, spy, "intrigue"))
    if intr < SPY_MIN: return
    minute = int(day_ord) * 1440 + 600
    for tid, cid, office, sc, source, bucket, ref_id in targets:
        lk = f"{tid}|{source}"
        if tid in bucket:
            leaks.pop(lk, None); continue
        p_cul = culprit_chance(intr, int(om._skill(conn, sc, "intrigue")))
        if h01(f"{'culprit' if office == 'steward' else 'culprit_mar'}|{spy}|{sc}|{mk}") < p_cul:
            bucket[tid] = {"cid": sc, "mk": mk}; leaks.pop(lk, None); continue
        if lk not in leaks and h01(f"leak_whisper|{spy}|{tid}|{source}|{mk}") < _clamp(p_cul * LEAK_WHISPER_MULT, 0.08, 0.55):
            cn_r = _rows(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.name ORDER BY l.id LIMIT 1", {"c": str(cid)}) if cid else []
            cname = str(cn_r[0][0] or cid) if cn_r else str(tid)
            leaks[lk] = {"title_id": tid, "county_id": cid, "source": source, "mk": mk, "day": int(day_ord),
                         "told_unknown": True, "text": f"Coin is leaking from {cname}'s {'renders' if source == 'renders' else 'garrison payroll'}."}
            try:
                from db import deeds
                drows = _rows(conn, "MATCH (d:Deed {kind: 'embezzlement'}) WHERE d.ref_id = $r RETURN d.id ORDER BY d.minute DESC, d.id LIMIT 1", {"r": ref_id})
                if drows and not deeds.via_of(conn, pid, drows[0][0]):
                    deeds.learn(conn, pid, drows[0][0], "told_unknown", minute, source=spy, queue=False)
            except Exception as exc:
                print(f"[intel] leak whisper deed skipped ({tid}): {exc}")
    p_clm = _clamp(CLAIM_BASE + CLAIM_SLOPE * intr, CLAIM_MIN, CLAIM_MAX)
    for cl, tid, kind in claims_against(conn, pid, day_ord):
        key = f"{cl}|{tid}"
        if key in claims or h01(f"claimant|{spy}|{cl}|{tid}|{mk}") >= p_clm: continue
        claims[key] = {"cid": cl, "tid": tid, "kind": kind, "mk": mk}
        try:
            from db import name_knowledge
            name_knowledge.ensure_knows_name(conn, pid, cl, "spymaster", minute)
        except Exception as exc:
            print(f"[intel] claimant name skipped: {exc}")


def culprit_of(state, title_id, office="steward"):
    """The cid of the skimming officer the spymaster has named at this title, or ''."""
    return ((state.get("intel") or {}).get("culprit_marshal" if office == "marshal" else "culprit") or {}).get(title_id, {}).get("cid") or ""


# ---------------------------------------------------------------------------
# The view (pure) - the Economy book's `intel` block
# ---------------------------------------------------------------------------

def _last_render_d(conn, title_id):
    """The render line of the title's last monthly account, pence (0 when none)."""
    rows = _rows(conn, "MATCH (l:LedgerNode {title_id: $t, kind: 'month'}) "
                       "RETURN l.lines ORDER BY l.day DESC LIMIT 1", {"t": title_id})
    if not rows:
        return 0
    try:
        for ln in json.loads(rows[0][0] or "[]"):
            if str(ln.get("label", "")).startswith("Render of") and int(ln.get("amount", 0)) > 0:
                return int(ln["amount"])
    except (TypeError, ValueError):
        pass
    return 0


def _round_take(d):
    step = 12 if d < 240 else 60 if d < 1200 else 240
    return max(step, int(round(d / float(step))) * step)


def _known_name(conn, pid, cid):
    """The soul's name if the lord knows it (the name door), else None - for the book's words."""
    if not cid:
        return None
    try:
        from db import name_knowledge
        if not name_knowledge.knows_name(conn, pid, cid):
            return None
        r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
        return (r[0][0] or None) if r else None
    except Exception:
        return None


def realm_view(conn, state, pid, held, day_ord):
    """Everything the lord's council tells him of his own realm, from the readings
    of the month. `held` = [(title id, county id, blob)]. Pure: no write.

        steward / marshal   {"cid", "tier" | "exact"} of the seated man, or None
        corruption          [{"county_id", "title_id", "band", "vague", "worst",
                              "trend", "rumour"}]   band null with no steward
        banditry            [{"county_id", "band", "trend", "exact", "stale"}]
        unrest              [{"title_id", "band", "trend"}]
        spymaster           None, or {"cid", "at_home", "worst": {"county_id",
                              "take_band", "take_about_d"} | None, "culprit":
                              {"title_id", "cid"} | None, "claims": [{"cid",
                              "title_id", "kind"}]}"""
    from db import graft, finance_roads as fr
    mk = month_key(day_ord)
    it = state.get("intel") or {}
    corr_s, road_s, unr_s = it.get("corr") or {}, it.get("road") or {}, it.get("unrest") or {}
    om = _om()
    mgate = marshal_gate(conn, pid, mk)
    gates = {tid: steward_gate(conn, state, pid, tid, mk) for tid, _c, _b in held}
    seated_stw = next((g for g in gates.values() if g), None)
    trues = {cid: graft.corruption_of(blob) for _t, cid, blob in held}
    worst_cid = ""
    if len(held) >= 2 and trues:
        worst_cid = sorted(trues, key=lambda c: (-trues[c], c))[0]
    corruption, banditry, unrest = [], [], []
    for tid, cid, blob in held:
        g = gates.get(tid)
        rd = corruption_reading(g, trues[cid], cid, mk, worst=(cid == worst_cid))
        row = {"county_id": cid, "title_id": tid,
               "band": rd["band"] if rd else None, "vague": rd["vague"] if rd else False,
               "worst": rd["worst"] if rd else False, "trend": None,
               "rumour": None if g else rumour_of(trues[cid])}
        if g is not None and g["tier"] != "low":
            pv = corr_s.get(cid)
            row["trend"] = trend_of(trues[cid], pv[0] if pv else None)
        corruption.append(row)
        b = fr.banditry_of(blob)
        pv = road_s.get(cid)
        rr = road_reading(mgate, b, pv[0] if pv else None,
                          (state.get("roads_trend") or {}).get(cid, 0))
        banditry.append(dict(rr, county_id=cid))
        u = int((state.get("unrest") or {}).get(tid, 0))
        pu = unr_s.get(tid)
        unrest.append({"title_id": tid, "band": unrest_band(u),
                       "trend": trend_of(u, pu[0] if pu else None)})
    out = {"steward": ({"cid": seated_stw["cid"], "tier": seated_stw["tier"]}
                       if seated_stw else None),
           "marshal": ({"cid": mgate["cid"], "exact": mgate["exact"]} if mgate else None),
           "corruption": corruption, "banditry": banditry, "unrest": unrest,
           "spymaster": None}
    spy = om.seat_holder(conn, pid, "spymaster")
    if spy:
        at_home = bool(om.on_duty(state, spy, day_ord))
        sp = {"cid": spy, "at_home": at_home, "worst": None, "culprit": None, "leaks": [], "claims": []}
        intr = int(om._skill(conn, spy, "intrigue"))
        if at_home and intr >= SPY_MIN and held:
            wc = sorted(trues, key=lambda c: (-trues[c], c))[0]
            wt = next(t for t, c, _b in held if c == wc)
            c = trues[wc]
            render = _last_render_d(conn, wt)
            take = int(render * (c / 250.0) / max(0.4, 1.0 - c / 250.0)) if render else 0
            sp["worst"] = {"county_id": wc, "take_band": band_key(take, TAKE_FLOORS),
                           "take_about_d": _round_take(take) if take else 0}
            for tid, rec in sorted((it.get("culprit") or {}).items()):
                sp["culprit"] = {"title_id": tid, "cid": rec.get("cid"),
                                 "name": _known_name(conn, pid, rec.get("cid"))}
                break
            sp["leaks"] = [dict(r) for _k, r in sorted((it.get("leaks") or {}).items())]
            sp["claims"] = [{"cid": r["cid"], "title_id": r["tid"], "kind": r["kind"],
                             "name": _known_name(conn, pid, r["cid"])}
                            for _k, r in sorted((it.get("claims") or {}).items())]
        out["spymaster"] = sp
    return out
