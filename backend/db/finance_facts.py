"""
finance_facts — tiered ledger memory for dialogue & council prompts.

Single source of truth: reads directly from TitleNode.gold, LedgerNode,
finance_state, finance_works, finance_military, render_ride, finance_audit
and council_intel. Plain factual lines only (never speech, never example
dialogue).

Access tiers:
  * Steward (keeper of the book) — full live ledger: exact £/s/d coffers,
    standing orders, latest monthly LedgerNode lines + prior-month net,
    recent non-month LedgerNode entries, named render-ride shortfalls,
    active works, standing debts/geld, private dishonest-steward note
    (for the steward alone, never leaked to other tiers), steward ask,
    tidings, and closed-world grounding anchor.
  * Chancellor — exact £/s/d ledger summary + audit state + closed-world anchor.
  * Formal Council Table (formal_council=True) — open Table Roll with exact
    £/s/d coffers, latest monthly account, recent moves/anomalies/works/debts,
    and closed-world anchor for every seated councillor at the board.
  * Spymaster — spy_staff lines + council_intel home watch (worst county graft,
    caught culprit if intrigue cleared the gate, claimants, shire unrest).
  * Marshal / Constable / Castellan — retinue/knight wage bill & drill +
    banditry drain bands from council_intel + marshal goals/facts.
  * Master of Works — treasury affordability alongside foreman.works_lines.
  * Counting-room staff (WITNESS_ROLES: seneschal, chamberlain, clerk, pantler,
    butler) — lighter chest + latest account summary (never private skim).
  * Sworn men — arrears / well-paid hall; empty-chest hall rumor.
  * Non-council / outsiders / foreign officers — [].
"""
import calendar
import datetime
import json
import re

from db import finance_model as fm

GREAT_OFFICES = ("steward", "chancellor", "marshal", "spymaster")
COUNTING_ROLES = ("seneschal", "chamberlain", "clerk", "pantler", "butler")
OFFICER_PRECEDENCE = ("steward", "chancellor", "marshal", "spymaster", "chaplain", "physician",
                      "guard_captain", "master_of_works", "constable", "castellan", "seneschal",
                      "chamberlain", "clerk", "pantler", "butler")
OFFICER_TOKENS, SWORN_TOKENS, LOAN_SOON_D = frozenset(OFFICER_PRECEDENCE), frozenset({"household_knight", "knight", "guard", "guard_sergeant"}), 14
FAITH_PARISHES_HEADER, CHEST_HEADER = "SECTION 0.77: THE FAITH & PARISHES", "SECTION 0.77: THE CHEST"
PORTFOLIO_HEADERS = {"chaplain": FAITH_PARISHES_HEADER, "physician": "SECTION 0.77: THE INFIRMARY & HOUSEHOLD", "guard_captain": "SECTION 0.77: THE WATCH & GAOL", "town_mayor": "SECTION 0.77: THE TOWN & MARKET"}
_WORK_PURPOSE = {"mill": "render/flour", "granary": "food stores", "market_charter": "market dues", "mine_works": "ore/render", "walls": "keep defence", "town_walls": "town defence", "barracks": "lances/order", "armoury": "levy edge", "muster_yard": "levies/slots", "stables": "march speed", "harbour": "port trade", "cog": "sea trade", "toll_house": "bridge tolls", "ind:bakery": "bread", "ind:brewery": "ale", "ind:mill": "flour", "ind:woodcutter": "timber", "ind:quarry": "stone", "ind:smith": "ironwork", "ind:weaver": "cloth", "ind:fishery": "fish", "ind:salter": "salt meat", "ind:saltern": "salt", "ind:kiln": "charcoal", "ind:shepherds": "wool", "ind:hunting_lodge": "furs", "ind:vineyard": "wine", "ind:mine": "ore"}
CLOSED_WORLD_LINE = "These are the whole of the entries set down in the account book; any sum, purchase, or name not listed here does not stand in the ledger."
BUDGET_STEWARD, BUDGET_TABLE, BUDGET_CHANCELLOR, BUDGET_CHANCELLOR_AUDIT = 8, 7, 7, 8
BUDGET_SPYMASTER, BUDGET_MARSHAL, BUDGET_WORKS, BUDGET_ROLE, BUDGET_COUNTING, BUDGET_SWORN = 6, 6, 4, 5, 4, 3

_TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
_TREND_WORD = {-1: " (falling)", 0: "", 1: " (rising)"}

FISCAL_MOTION_KINDS = frozenset({
    "start_work", "build_walls", "take_loan", "repay_loan",
    "set_tax", "set_policy", "tallage", "audit", "pay_geld", "buy_cargo",
})


# ---------------------------------------------------------------------------
# Small DB & formatting helpers (pure reads)
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _today_date(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0] if row else None
    if d is None:
        return None
    if hasattr(d, "date"):
        d = d.date()
    return d


def _today(conn):
    d = _today_date(conn)
    return d.toordinal() if d is not None else 0


def _fmt_day(day_ord):
    try:
        d = datetime.date.fromordinal(int(day_ord))
        return f"{d.day} {fm.MONTH_NAMES[d.month - 1][:3]} {d.year}"
    except Exception:
        return str(day_ord)


def _fmt_signed(pence):
    p = int(pence or 0)
    if p > 0:
        return f"+{fm.fmt_lsd(p)}"
    if p < 0:
        return f"-{fm.fmt_lsd(-p)}"
    return fm.fmt_lsd(0)


def _player_id(conn):
    row = _one(
        conn,
        "MATCH (p:Character) WHERE 'Player' IN p.roles "
        "RETURN p.id ORDER BY p.id LIMIT 1",
    )
    return row[0] if row else None


def _player_titles(conn, player_id):
    """[(title_id, name, tier, gold)] held by player_id — one read."""
    if not player_id:
        return []
    return [
        (r[0], r[1] or r[0], r[2] or "Count", int(r[3] or 0))
        for r in _rows(
            conn,
            "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id, t.name, t.tier, coalesce(t.gold, 0) ORDER BY t.id",
            {"p": player_id},
        )
    ]


def _top_title(titles):
    return max(titles, key=lambda t: (_TIER_ORDER.get(t[2], 0), t[0]))


def _held_counties(conn, player_id):
    """[(title_id, county_id, county_name, blob_dict)] for held county titles."""
    out, seen = [], set()
    if not player_id:
        return out
    for tid, cid, cname, raw in _rows(
        conn,
        "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
        "-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) "
        "RETURN DISTINCT t.id, l.id, l.name, l.blob ORDER BY t.id, l.id",
        {"p": player_id},
    ):
        if cid in seen:
            continue
        seen.add(cid)
        try:
            blob = json.loads(raw or "{}") or {}
        except (TypeError, ValueError):
            blob = {}
        out.append((tid, cid, cname or cid, blob if isinstance(blob, dict) else {}))
    return out


def _char_name(conn, cid):
    if not cid:
        return ""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row and row[0] else "") or ""


def _loc_name(conn, lid):
    if not lid:
        return ""
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": lid})
    return (row[0] if row and row[0] else "") or lid


def _title_name(conn, tid):
    if not tid:
        return ""
    row = _one(conn, "MATCH (t:TitleNode {id: $id}) RETURN t.name", {"id": tid})
    return (row[0] if row and row[0] else "") or tid


def _char_service(conn, npc_cid):
    """(council_of, serves_cid) guarded for pre-boot worlds lacking lazy columns."""
    council_of, serves_cid = "", ""
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')",
            {"c": npc_cid},
        )
        if row:
            council_of = str(row[0] or "")
    except Exception:
        council_of = ""
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $c}) RETURN coalesce(c.serves_cid, '')",
            {"c": npc_cid},
        )
        if row:
            serves_cid = str(row[0] or "")
    except Exception:
        serves_cid = ""
    return council_of, serves_cid


def _home_fort_of(conn, cid):
    """Climb LOCATED_IN -> CONTAINS in Python (Kuzu law 2 & 3) to a Fortification."""
    rows = _rows(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.type ORDER BY l.id",
        {"c": cid},
    )
    if not rows:
        return None
    loc, typ = rows[0]
    for _ in range(7):
        if typ == "Fortification":
            return loc
        up = _rows(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $l}) "
            "RETURN p.id, p.type ORDER BY p.id",
            {"l": loc},
        )
        if not up:
            return None
        loc, typ = up[0]
    return None


def _in_player_household(conn, npc_cid, player_id):
    """True if npc_cid lives in a fort held by player_id or answers to player_id."""
    fort = _home_fort_of(conn, npc_cid)
    if fort:
        try:
            from db import household_roles as hr
            lord = hr.lord_of_keep(conn, fort)
            if lord:
                return lord == player_id
        except Exception:
            pass
    try:
        from db import lieges
        return lieges.ruler_of_subject(conn, npc_cid) == player_id
    except Exception:
        return False


def _belongs_to_player(conn, npc_cid, player_id, office, council_of, serves_cid, state, titles):
    """Verify npc_cid serves player_id's council or seat household (never a foreign house)."""
    if not npc_cid or not player_id or npc_cid == player_id:
        return False
    # Explicit council_of is authoritative: a foreign ruler's councillor never sees player books.
    if council_of:
        return council_of == player_id
    if office == "master_of_works":
        try:
            from db import foreman
            fm_rec = foreman.of_lord(conn, player_id)
            if fm_rec:
                return fm_rec.get("cid") == npc_cid
        except Exception:
            pass
        return _in_player_household(conn, npc_cid, player_id)
    if office in GREAT_OFFICES:
        # Check live seated officer first so a dismissed former officer living in the keep
        # does not continue seeing the ledger after another soul takes the seat.
        try:
            from db import officer_missions as om
            seated = om.seat_holder(conn, player_id, office)
            if seated:
                return seated == npc_cid
        except Exception:
            pass
        if office == "steward":
            snaps = state.get("steward") or {}
            if any((snaps.get(t[0]) or {}).get("cid") == npc_cid for t in titles):
                return True
        if serves_cid == player_id:
            return True
        return _in_player_household(conn, npc_cid, player_id)
    if serves_cid == player_id:
        return True
    return _in_player_household(conn, npc_cid, player_id)


def _resolve_office(roles):
    """Pick highest-precedence office token deterministically."""
    if roles & {"physician", "court_physician", "surgeon", "healer"}:
        roles = set(roles) | {"physician"}
    if roles & {"captain_of_the_guard", "guard_sergeant", "captain"}:
        roles = set(roles) | {"guard_captain"}
    for tok in OFFICER_PRECEDENCE:
        if tok in roles:
            return tok
    if any(r.split("_")[-1] in ("chaplain", "bishop", "priest", "volkhv", "godi", "imam", "rabbi", "kam", "perfect", "priestess", "philosopher") for r in roles):
        return "chaplain"
    return None


def _lord_pov(text):
    """Convert player-addressed tidings ('your summons.') to 3rd-person NPC-safe prose."""
    s = " ".join(str(text or "").split()).strip().rstrip(".")
    for pat, rep in ((r"\bYour\b", "The lord's"), (r"\byour\b", "the lord's"), (r"\bYou have\b", "The lord has"),
                     (r"\byou have\b", "the lord has"), (r"\bYou were\b", "The lord was"), (r"\byou were\b", "the lord was"),
                     (r"\bYou\b", "The lord"), (r"\byou\b", "the lord")):
        s = re.sub(pat, rep, s)
    return s

def _coffers_str(titles, tname, total_gold):
    """Format coffers without duplicate short names or redundant 0d secondary titles."""
    funded = [t for t in titles if t[3] != 0]
    if len(funded) <= 1:
        return f"{(funded[0][1] if funded else tname)}: {fm.fmt_lsd(total_gold)}"
    shown = funded[:4]
    shorts = [_short_title(t[1]) for t in shown]
    counts = {s: shorts.count(s) for s in shorts}
    return f"{fm.fmt_lsd(total_gold)} ({', '.join(f'{(t[1] if counts[sh] > 1 else sh)} {fm.fmt_lsd(t[3])}' for t, sh in zip(shown, shorts))})"

def _office_mission_purse(state, pid, office, today, actions_lbl):
    """(active_mission_str, purse_str) shared by council officer briefs."""
    act_s, purse_s = "", ""
    try:
        from db import council_inspections as ci, officer_missions as om
        mv = om.view(state, pid, today)
        mlist = mv if isinstance(mv, list) else ((mv or {}).get("missions") or [])
        act = [m for m in mlist if m.get("state") in om.ACTIVE and (om.MISSION_KINDS.get(m.get("kind") or "") or {}).get("role") == office]
        if act: act_s = f"mission {act[0].get('kind')} ({int(act[0].get('days_left') or 0)}d left)"
        cap = int(ci.OFFICE_CAPS_D.get(office, 0))
        if cap > 0:
            rem = max(0, cap - int(ci.fortnight_spent(state, office, today)))
            purse_s = f"purse {rem}/{cap}d ({actions_lbl})"
    except Exception: pass
    return act_s, purse_s

def _first_account_line(conn, today_d, state, tid, tier, counties, est):
    """Clear Year-1/Month-1 phrasing + deterministic prior-month (Dec 1065) baseline estimate."""
    d = today_d or datetime.date(1066, 1, 1)
    close_s = f"First monthly account closes {calendar.monthrange(d.year, d.month)[1]} {fm.MONTH_NAMES[d.month - 1]}"
    if not counties: return f"{close_s}; no prior ledger sheet on file."
    py, pm = (d.year - 1, 12) if d.month == 1 else (d.year, d.month - 1)
    coin_est = 0
    try:
        from db import finance_engine as fe, finance_works as fw
        tax_r = (state.get("tax") or {}).get(tid, "customary")
        for ctid, cid, _cn, blob in counties:
            kids = _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] RETURN l.type", {"c": cid})
            drow = {"county": cid, "blob": blob, "Settlement": sum(1 for r in kids if r[0] == "Settlement"), "Village": sum(1 for r in kids if r[0] == "Village")}
            ra = fw.render_adders(blob, drow["Village"], mine_richness=fw.mine_richness_of(conn, cid)) if callable(getattr(fw, "render_adders", None)) else {}
            coin_est += int(fe._render_month(ctid, drow, py, pm, tax_r, 10, base_add=int((ra or {}).get("base_add") or 0), survey_mult=float(blob.get("survey_mult") or 1.0), mine_add=int((ra or {}).get("mine_add") or 0))[1] or 0)
    except Exception: pass
    bill_est = int(est or 0) or (int(round(coin_est * fm.HOUSEHOLD_INCOME_SHARE)) + fm.lighting_cost(fm.HOUSEHOLD_TIER.get(tier, 2), pm) if coin_est > 0 else 0)
    if coin_est <= 0: return f"{close_s}; no prior-month sheet struck before {fm.MONTH_NAMES[d.month - 1][:3]} {d.year}."
    return f"{close_s}; {fm.MONTH_NAMES[pm - 1][:3]} {py} baseline estimate: ~{fm.fmt_lsd(coin_est)} coin render, ~{fm.fmt_lsd(bill_est)} bills (est. net {_fmt_signed(coin_est - bill_est)}; no prior ledger sheet struck)."

def _startable_works(conn, state, pid, tid, cid):
    """(startable_dict, econ_st) for one county inside a single sites pass."""
    from db import finance_works as fw, sites as _sites_ff
    econ_st = fw._get_econ_for_needs(conn, state)
    st_e = {**state, "_econ": econ_st} if isinstance(econ_st, dict) else state
    own = _sites_ff._pass(conn) is None
    mine = _sites_ff.begin_pass(conn, st_e) if own else None
    try: v = fw.view(conn, st_e, {"id": tid or "", "holder_cid": pid, "county_ids": [cid]}, light=True)
    finally:
        if own and _sites_ff._pass(conn) is mine: _sites_ff.end_pass(conn)
    row = next((c for c in (v.get("counties") or []) if c.get("county_id") == cid), None)
    return ((row or {}).get("startable") or {}), (econ_st if isinstance(econ_st, dict) else {})

def _steward_works_line(conn, state, pid, counties):
    """Built works + condition, active work, and up to 4 buildable works from finance_works.WORKS."""
    if not counties: return ""
    try:
        from db import council_briefing as cb, finance_works as fw
        sc = cb._seat_county(conn, pid, counties) or counties[0]
        tid, cid, cname, blob = sc
        built = [f"{(fw.WORKS.get(k) or {}).get('name', k).title()} ({int(e.get('condition', 100))}%)" for k, e in sorted((fw.works_of(blob).get("built") or {}).items()) if isinstance(e, dict)]
        act_parts = _active_works_parts([sc])
        startable, econ_st = _startable_works(conn, state, pid, tid, cid)
        cty_e = (econ_st.get("counties") or {}).get(cid) or {}
        pr, want = (cty_e.get("price") or {}), set()
        if max(float(pr.get("bread_batch", 1) or 1), float(pr.get("flour_sack", 1) or 1)) >= 1.6: want |= {"ind:bakery", "mill", "ind:mill"}
        if float(pr.get("ale_cask", 1) or 1) >= 1.6: want.add("ind:brewery")
        if str(cty_e.get("band") or "") in ("lean", "dearth", "famine"): want.add("granary")
        cands = sorted(((0 if k in want else 1, 0 if w.get("ok") else 1, int(w.get("cost_d") or 0), k, w) for k, w in startable.items() if w.get("ok") or w.get("reason") == "short_coin"), key=lambda x: x[:4])
        buildable = [f"{str(w.get('name') or k).title()} ({fm.fmt_lsd(int(w.get('cost_d') or 0))}, {int(w.get('weeks') or 0)}w, {_WORK_PURPOSE.get(k, 'output')}{'' if w.get('ok') else ', short coin'})" for _a, _b, _c, k, w in cands[:4]]
        bits = [f"built: {', '.join(built[:4]) or 'none'}"] + ([f"active: {act_parts[0]}"] if act_parts else []) + (["buildable: " + "; ".join(buildable)] if buildable else [])
        return f"Works ({cname}): " + "; ".join(bits) + "."
    except Exception as exc:
        print(f"[finance_facts] steward works line skipped: {exc}"); return ""

def _recent_council_motions_line(conn, state, tid, fort_id, limit=3):
    """Recent carried or rejected council motions (including rejected votes from resolved sittings)."""
    items, seen = [], set()
    def _add(lbl, ver, ds="", extra=""):
        lbl = str(lbl or "").strip().rstrip(".")[:72]
        if lbl and (lbl.lower(), ver) not in seen:
            seen.add((lbl.lower(), ver)); items.append(f"{ds + ': ' if ds else ''}{lbl} ({ver}{extra})")
    if fort_id:
        try:
            for abs_m, raw in _rows(conn, "MATCH (e:EventNode) WHERE e.type = 'council_sitting' AND e.state = 'resolved' AND e.fort_id = $f RETURN e.abs_minute, e.detail ORDER BY e.abs_minute DESC, e.id DESC LIMIT 6", {"f": fort_id}):
                res = (json.loads(raw or "{}") or {}).get("resolution") or {}
                if not isinstance(res, dict): continue
                ds = _fmt_day(int(res.get("closed_abs") or abs_m or 0) // 1440) if int(res.get("closed_abs") or abs_m or 0) > 0 else ""
                for it in (res.get("items") or ()):
                    if isinstance(it, dict) and it.get("verdict") in ("carried", "rejected"): _add(it.get("line") or it.get("kind"), it["verdict"], ds)
                if res.get("motion") and res.get("verdict") in ("carried", "rejected"): _add(res["motion"], res["verdict"], ds)
        except Exception: pass
    for r in sorted(((state.get("council_recommendations") or {}).get(tid) or {}).values(), key=lambda x: -int((x or {}).get("sat_abs") or 0)):
        if isinstance(r, dict) and r.get("verdict") in ("carried", "rejected"): _add(((r.get("motion") or {}).get("line")) or ((r.get("motion") or {}).get("kind")), r["verdict"])
    for d in reversed((state.get("decisions") or [])[-6:]):
        if isinstance(d, dict) and d.get("title_id") == tid and d.get("kind"):
            arg_v = (d.get("args") or {}).get("key") or (d.get("args") or {}).get("rate") if isinstance(d.get("args"), dict) else ""
            _add(str(d["kind"]).replace("_", " ") + (f" ({arg_v})" if arg_v else ""), "carried" if d.get("ok") else "failed", _fmt_day(d["day"]) if d.get("day") else "", f", {d.get('by') or 'council'}")
    return ("Recent council motions: " + "; ".join(items[:limit]) + ".") if items else ""


def _trim_lines(lines, limit, keep_tail=None):
    """Drop empties and trim to `limit`, preserving `keep_tail` as the final line."""
    clean = [str(l).strip() for l in lines if l and str(l).strip()]
    if len(clean) <= limit:
        return clean
    if keep_tail and keep_tail in clean and limit >= 1:
        body = [l for l in clean if l != keep_tail]
        return body[: max(0, limit - 1)] + [keep_tail]
    return clean[:limit]


# ---------------------------------------------------------------------------
# LedgerNode & finance_state readers
# ---------------------------------------------------------------------------

def _fetch_ledgers(conn, tids):
    """(month_rows, move_rows) ordered newest-first across held titles."""
    if not tids:
        return [], []
    months, moves = [], []
    # crime-flow FR8b (O4): as the book itself (finance_engine.ledger_view) - no line dated after
    # today, and an opening crime's own keyed line (`|opening_`) unseen while it is unsurfaced:
    # these rows reach the steward's and council's prompts, a day before the lord is told
    td = _today(conn) or 10 ** 7
    hide_open = False
    try:
        from db import opening_hook as _oh
        hide_open = not _oh.is_surfaced(_oh._player_county_blob(conn)[2])
    except Exception:
        hide_open = False
    try:
        for r in _rows(
            conn,
            "MATCH (l:LedgerNode) WHERE l.title_id IN $tids AND l.kind = 'month' AND l.day <= $td "
            "RETURN l.id, l.title_id, l.day, l.kind, l.net, l.lines "
            "ORDER BY l.day DESC, l.id DESC LIMIT 6",
            {"tids": tids, "td": int(td)},
        ):
            if hide_open and "|opening_" in str(r[0] or ""):
                continue
            try:
                items = json.loads(r[5] or "[]")
            except (TypeError, ValueError):
                items = []
            months.append({
                "id": r[0], "title_id": r[1], "day": int(r[2] or 0),
                "kind": r[3] or "month", "net": int(r[4] or 0),
                "lines": items if isinstance(items, list) else [],
            })
    except Exception as exc:
        print(f"[finance_facts] monthly ledger read skipped: {exc}")
    try:
        for r in _rows(
            conn,
            "MATCH (l:LedgerNode) WHERE l.title_id IN $tids AND l.kind <> 'month' AND l.day <= $td "
            "RETURN l.id, l.title_id, l.day, l.kind, l.net, l.lines "
            "ORDER BY l.day DESC, l.id DESC LIMIT 12",
            {"tids": tids, "td": int(td)},
        ):
            if hide_open and "|opening_" in str(r[0] or ""):
                continue
            if len(moves) >= 8:
                break
            try:
                items = json.loads(r[5] or "[]")
            except (TypeError, ValueError):
                items = []
            moves.append({
                "id": r[0], "title_id": r[1], "day": int(r[2] or 0),
                "kind": r[3] or "", "net": int(r[4] or 0),
                "lines": items if isinstance(items, list) else [],
            })
    except Exception as exc:
        print(f"[finance_facts] recent ledger moves skipped: {exc}")
    return months, moves


def _short_title(name):
    s = str(name or "")
    for pref in ("County of ", "Duchy of ", "Kingdom of ", "Barony of "):
        if s.startswith(pref):
            return s[len(pref):]
    return s


def _format_month_entry(month_rows, top_tid, titles_by_id, max_items):
    """(latest_line, prior_net_line_or_empty) from newest-first monthly LedgerNodes."""
    if not month_rows:
        return "No monthly account has been struck in the ledger yet.", ""
    latest_day = month_rows[0]["day"]
    latest_group = [m for m in month_rows if m["day"] == latest_day]
    # Put top title first so its household/render items are never crowded out.
    latest_group.sort(key=lambda m: (0 if m["title_id"] == top_tid else 1, m["title_id"]))
    total_net = sum(m["net"] for m in latest_group)
    parts = []
    multi = len(latest_group) > 1
    for m in latest_group:
        tshort = _short_title((titles_by_id.get(m["title_id"]) or ("", ""))[1])
        for it in m["lines"]:
            if not isinstance(it, dict):
                continue
            lbl = str(it.get("label") or "").strip()
            if not lbl:
                continue
            amt = int(it.get("amount") or 0)
            if multi and m["title_id"] != top_tid and tshort and tshort.lower() not in lbl.lower():
                lbl = f"{tshort}: {lbl}"
            if amt != 0:
                parts.append(f"{lbl} {_fmt_signed(amt)}")
            else:
                parts.append(lbl[:96])
            if len(parts) >= max_items:
                break
        if len(parts) >= max_items:
            break
    body = "; ".join(parts) if parts else "no line items recorded"
    latest_line = f"Last account ({_fmt_day(latest_day)}, net {_fmt_signed(total_net)}): {body}."

    prior_line = ""
    prior_days = [m["day"] for m in month_rows if m["day"] < latest_day]
    if prior_days:
        pday = prior_days[0]
        pnet = sum(m["net"] for m in month_rows if m["day"] == pday)
        prior_line = f"Prior account ({_fmt_day(pday)}): net {_fmt_signed(pnet)}."
    return latest_line, prior_line


def _custody_line(conn, pid, tid):
    """The chest's keeping (cases C4): who holds the OFFICE keys to the treasury chest of title
    `tid`, and the room it stands in - or, before the chest has a room, who the offices' seats are
    held by. OFFICE keys only (issuer treasury): a secretly cut copy is its holder's secret and
    never named here. Read-only (never ensure_chest). '' on any failure."""
    try:
        import dialogue_dynamic_ext as ddx
        from db import treasury_chest as tc, officer_missions as om
        chest = tc._chest(conn, tid)
        who, seen = [], set()
        if chest is not None:
            epoch = tc._epoch(chest)
            for holder, _kid, b in tc._keys_of_chest(conn, tc.chest_id(tid)):
                oh = b.get("office_holder") or holder
                if int(b.get("lock_epoch") or 0) != epoch or oh in seen:
                    continue
                # Carbon diff review: only the CURRENT seated holder carrying his office's key is
                # public custody; a dismissed officer's key, or one a thief now carries, is not.
                if b.get("office") and (holder != oh
                                        or om.seat_holder(conn, pid, str(b["office"])) != oh):
                    continue
                seen.add(oh)
                who.append((str(b.get("office") or ""), oh))
            room = _loc_name(conn, chest.get("room_id") or "")
            if who and room:
                names = "; ".join(f"{_char_name(conn, oh)} ({o.replace('_', ' ').title()})"
                                  if o else _char_name(conn, oh) for o, oh in sorted(who))
                return ddx.fill(ddx.DYN_CHEST_CUSTODY, room=room, who=names)
            offices = chest.get("offices") or tc.DEFAULT_OFFICES
        else:
            offices = tc.DEFAULT_OFFICES
        seen = set()        # Neon diff review: the keyed pass's `seen` must not hide a seat here
        held = []
        for o in offices:
            h = om.seat_holder(conn, pid, o)
            if h and h not in seen:
                seen.add(h)
                held.append(f"{_char_name(conn, h)} ({str(o).replace('_', ' ').title()})")
        if not held:
            return ""
        return ddx.fill(ddx.DYN_CHEST_CUSTODY_OFFICES, who="; ".join(held))
    except Exception as exc:
        print(f"[finance_facts] chest custody skipped: {exc}")
        return ""


def _bulk_names(conn, ids):
    """{cid: name} in one query."""
    ids = sorted({i for i in ids if i})
    if not ids:
        return {}
    try:
        return {r[0]: (r[1] or "") for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name", {"ids": ids})}
    except Exception:
        return {}


def _format_recent_moves(move_rows, limit, names=None):
    """Compact summary of recent non-month LedgerNode entries (draws, deposits, etc.)."""
    if not move_rows or limit <= 0:
        return ""
    parts = []
    for m in move_rows[:limit]:
        ds = _fmt_day(m["day"])
        kind = str(m.get("kind") or "")
        items = m.get("lines") or []
        by = ""
        if items and isinstance(items[0], dict):
            lbl = str(items[0].get("label") or kind or "entry").strip()
            amt = int(items[0].get("amount") or m.get("net") or 0)
            by = str(items[0].get("by") or "")
        else:
            lbl = kind or "entry"
            amt = int(m.get("net") or 0)
        # Note: treasury_move stores draw=+amt and deposit=-amt (purse perspective),
        # so print the unsigned sum beside the self-describing label.
        if kind in ("draw", "deposit"):
            entry = f"{ds}: {lbl} ({fm.fmt_lsd(abs(amt))})"
        elif amt != 0:
            entry = f"{ds}: {lbl} ({_fmt_signed(amt)})"
        else:
            entry = f"{ds}: {lbl}"
        # the hand that set the entry down (cases C4); names bulk-read once by the caller
        who = (names or {}).get(by, "") if by else ""
        if who:
            try:
                import dialogue_dynamic_ext as ddx
                entry = ddx.fill(ddx.DYN_LEDGER_ENTRY_BY, entry=entry, by=who)
            except Exception as exc:
                print(f"[finance_facts] ledger by skipped: {exc}")
        parts.append(entry)
    if not parts:
        return ""
    return "Recent ledger entries: " + "; ".join(parts) + "."


def _render_ride_line(conn, state, player_id, counties, today):
    """Named render-ride robberies & steward-detected reeve skims (respecting steward_gate)."""
    rides = (state or {}).get("render_rides") or {}
    towns = rides.get("towns") or {}
    if not towns:
        return ""
    county_id = rides.get("county") or ""
    mkey = rides.get("mkey") or ""
    d_ord = int(rides.get("day") or today or 0)
    # Find the held county title & blob for this ride so reported_skims uses the exact gate.
    ctid, blob = "", {}
    for tid, cid, _cname, b in counties:
        if cid == county_id:
            ctid, blob = tid, b
            break
    parts = []
    for sid in sorted(towns):
        t = towns[sid] or {}
        if int(t.get("robbed_d") or 0) > 0:
            head_name = _char_name(conn, t.get("head")) or f"the {str(t.get('style') or 'reeve').lower()}"
            style = str(t.get("style") or "reeve").lower()
            parts.append(
                f"{head_name}, {style} of {t.get('name') or sid}, robbed of "
                f"{fm.fmt_lsd(int(t['robbed_d']))} (delivered {fm.fmt_lsd(int(t.get('delivered_d') or 0))})"
            )
    if ctid and d_ord > 0:
        try:
            from db import render_ride as rr
            rep = rr.reported_skims(
                conn, state, {"id": ctid, "holder": player_id}, rides, blob, d_ord
            )
            for sid, shown in rep.get("named") or []:
                t = towns.get(sid) or {}
                head_name = _char_name(conn, t.get("head")) or f"the {str(t.get('style') or 'reeve').lower()}"
                style = str(t.get("style") or "reeve").lower()
                about = "about " if rep.get("tier") == "mid" else ""
                parts.append(
                    f"{head_name}, {style} of {t.get('name') or sid}, kept back "
                    f"{about}{fm.fmt_lsd(int(shown))} (delivered {fm.fmt_lsd(int(t.get('delivered_d') or 0))})"
                )
        except Exception as exc:
            print(f"[finance_facts] render_ride skims skipped: {exc}")
    if not parts:
        return ""
    tag = f" ({mkey})" if mkey else ""
    return f"Render ride{tag}: " + "; ".join(parts) + "."


def _active_works_parts(counties):
    """Compact descriptions of active works across held counties."""
    parts = []
    try:
        from db import finance_works as fw, finance_matters as fmat
    except Exception:
        return parts
    for _tid, _cid, cname, blob in counties:
        act = (fw.works_of(blob) or {}).get("active")
        if not act:
            continue
        wname = fmat._work_name(act.get("key"))
        done = int(act.get("weeks_done") or 0)
        weeks = int(act.get("weeks") or 0)
        bits = [f"{done}/{weeks} wks"]
        if int(act.get("due_d") or 0) > 0:
            bits.append(f"unpaid {fm.fmt_lsd(int(act['due_d']))}")
        elif int(act.get("stalled") or 0) > 0:
            bits.append("stalled")
        if act.get("lacks"):
            bits.append("needs " + ", ".join(str(x).replace("_load", "").replace("_", " ") for x in sorted(act["lacks"])))
        parts.append(f"{wname} in {cname} ({', '.join(bits)})")
    return parts


def _debts_parts(state, today, soon_only=False):
    """Compact descriptions of standing loans and any pending King's geld."""
    parts = []
    missed_map = state.get("loan_missed") or {}
    for key, sch in sorted((state.get("loan_sched") or {}).items()):
        s = dict((state.get("loans") or {}).get(key) or {})
        s.update(sch or {})
        amt = int(s.get("amount") or 0)
        if amt <= 0:
            continue
        due = int(s.get("day_due") or 0)
        who = s.get("creditor_name") or "creditor"
        is_missed = key in missed_map
        if soon_only and not is_missed and not (due > 0 and 0 <= due - today <= LOAN_SOON_D):
            continue
        if is_missed:
            status = "PAST DUE"
        elif due > 0 and today > 0:
            status = f"due in {due - today}d"
        else:
            status = "standing"
        parts.append(f"{who} {fm.fmt_lsd(amt)} ({status})")
    pend = (state.get("geld") or {}).get("pending")
    if pend and int(pend.get("amount") or 0) > 0:
        pled = " (pled)" if pend.get("pled") else ""
        parts.append(f"King's geld {fm.fmt_lsd(int(pend['amount']))}{pled}")
    return parts


def _steward_private_skim_line(conn, state, steward_cid, titles, today, today_d):
    """Private line for the Steward ALONE if he has executed or queued a skim.
    Never called for 'table', 'chancellor', or 'counting' scopes."""
    if not steward_cid or not titles:
        return ""
    executed_total = 0
    executed_months = 0
    latest_pence = 0
    try:
        from db import finance_audit as fa
        cutoff = max(0, (int(today) - fa.AUDIT_WINDOW_DAYS) * 1440) if today else 0
        for tid, _tname, _tier, _gold in titles:
            deeds_list = fa.skim_deeds_of(conn, steward_cid, tid, cutoff)
            for _did, pence in deeds_list:
                if pence > 0:
                    executed_total += int(pence)
                    executed_months += 1
                    latest_pence = int(pence)
    except Exception as exc:
        print(f"[finance_facts] steward skim deeds skipped: {exc}")

    pending_mkey = ""
    try:
        from db import reaction_lane as rl
        tids_set = {t[0] for t in titles}
        check_months = []
        if today_d is not None:
            cur_mk = f"{today_d.year:04d}-{today_d.month:02d}"
            nxt_mk = rl.month_key_after(today_d.year, today_d.month)
            check_months = [nxt_mk, cur_mk]
        # Pure read of in-memory _skim and persisted state["skim_mind"] (no state mutation).
        skim_mind = (state.get("skim_mind") or {}) if isinstance(state, dict) else {}
        mem_skim = getattr(rl, "_skim", {}) or {}
        for mk in check_months:
            for tid in sorted(tids_set):
                act = mem_skim.get((steward_cid, tid, mk)) or skim_mind.get(f"{steward_cid}|{tid}|{mk}")
                if act == "skim":
                    pending_mkey = mk
                    break
            if pending_mkey:
                break
        if not pending_mkey:
            # Scan any future skim entry for this steward & held title.
            for (sc, tid, mk), act in sorted(mem_skim.items()):
                if sc == steward_cid and tid in tids_set and act == "skim":
                    pending_mkey = mk
                    break
        if not pending_mkey:
            pref = f"{steward_cid}|"
            for k, act in sorted(skim_mind.items()):
                if act == "skim" and k.startswith(pref):
                    parts = k.split("|", 2)
                    if len(parts) == 3 and parts[1] in tids_set:
                        pending_mkey = parts[2]
                        break
    except Exception as exc:
        print(f"[finance_facts] steward pending skim read skipped: {exc}")

    if executed_total > 0 and pending_mkey:
        return (
            f"Private (yours alone — not in the book): you pocketed {fm.fmt_lsd(executed_total)} "
            f"across {executed_months} recent account(s) (most recently {fm.fmt_lsd(latest_pence)}), "
            f"left out of the reported render, and you have resolved to skim again at the next account ({pending_mkey})."
        )
    if executed_total > 0:
        return (
            f"Private (yours alone — not in the book): you pocketed {fm.fmt_lsd(executed_total)} "
            f"across {executed_months} recent account(s) (most recently {fm.fmt_lsd(latest_pence)}), "
            f"omitted from the render set down in the ledger."
        )
    if pending_mkey:
        return (
            f"Private (yours alone — not in the book): you have not yet taken coin from the chest, "
            f"but you have resolved to skim a share of the render at the next account ({pending_mkey})."
        )
    return ""


# ---------------------------------------------------------------------------
# Public API 1: Single-source-of-truth ledger_lines()
# ---------------------------------------------------------------------------

def ledger_lines(conn, player_id=None, scope="full", steward_cid=None):
    """Grounded ledger facts for `player_id`'s house, read from the one live store.

    `scope`:
      * "full"       — Steward (coffers, standing orders, latest month + prior net,
                       recent non-month entries, render-ride shortfalls, works,
                       debts, optional private skim note, closed-world anchor).
      * "chancellor" — Chancellor (coffers + tax, latest month, recent entries,
                       render-ride shortfalls, works/debts, closed-world anchor).
      * "table"      — Open Formal Council Table Roll (compact coffers, latest
                       month, recent moves/anomalies/works/debts, closed-world anchor).
      * "counting"   — Counting-room staff (2-3 lighter lines: coffers, latest
                       account summary, recent moves or due debts).
    """
    try:
        from db import finance_engine as fe, finance_policy as pol
    except Exception:
        return []
    pid = player_id or _player_id(conn)
    if not pid:
        return []
    titles = _player_titles(conn, pid)
    if not titles:
        return []

    state = fe._load_state(conn)
    today_d = _today_date(conn)
    today = today_d.toordinal() if today_d is not None else 0
    titles_by_id = {t[0]: t for t in titles}
    tids = [t[0] for t in titles]
    tid, tname, _tier, gold = _top_title(titles)
    total_gold = sum(t[3] for t in titles)
    est = sum(int((state.get("expenses_est") or {}).get(t[0], 0)) for t in titles)
    top_est = int((state.get("expenses_est") or {}).get(tid, 0))
    band = pol.treasury_band(gold, top_est) if top_est > 0 else pol.treasury_band(total_gold, est)
    arrears = max(int((state.get("arrears") or {}).get(t[0], 0)) for t in titles)

    tax = (state.get("tax") or {}).get(tid, "customary")
    tax_next = (state.get("tax_next") or {}).get(tid)
    tax_str = f"{tax} (next: {tax_next})" if tax_next and tax_next != tax else tax

    month_rows, move_rows = _fetch_ledgers(conn, tids)
    counties = _held_counties(conn, pid) if scope in ("full", "chancellor", "table") else []

    lines = []

    # 1. Coffers line (exact £/s/d, deduplicated)
    coffers_s = _coffers_str(titles, tname, total_gold)
    bill_s = f"; est. monthly bills {fm.fmt_lsd(est)}" if est > 0 else ""
    arr_s = f"; wages {arrears} month(s) in arrears" if arrears > 0 else ""

    if scope == "table":
        lines.append(f"Open council ledger — coffers {coffers_s} ({band}{bill_s}; tax {tax_str}{arr_s}).")
    elif scope == "chancellor":
        lines.append(f"Coffers: {coffers_s} ({band}{bill_s}; tax {tax_str}{arr_s}).")
    elif scope == "counting":
        lines.append(f"The chest holds {coffers_s} ({band}{bill_s}{arr_s}).")
    else:
        lines.append(f"Coffers: {coffers_s} ({band} — {pol.band_facts(band)}{bill_s}{arr_s}).")

    # 2. Standing orders + real adjustable knobs (full scope only)
    if scope == "full":
        pol_map = pol.policy_of(state, tid)
        order_bits = [f"tax {tax_str} [light/customary/harsh]", f"table {pol_map.get('table', 'customary')} [lean/customary/lordly]",
                      f"repairs {pol_map.get('repairs', 'customary')} [deferred/customary/full]", f"alms {pol_map.get('alms', 'customary')} [none/customary/open]",
                      f"focus {pol_map.get('focus', 'accounts')} [accounts/trade/stores]", f"barn_sales {pol_map.get('barn_sales', 'keep')}", f"seed_loans {pol_map.get('seed_loans', 'customary')}"]
        if (wcap := int(pol_map.get("wage_cap") or 0)) > 0: order_bits.append(f"wage cap {fm.fmt_lsd(wcap)}")
        lines.append("Standing orders: " + ", ".join(order_bits) + ".")

    # 3. Latest monthly account (or clear Year-1 closing date + Dec 1065 baseline)
    max_items = 8 if scope == "full" else 7 if scope in ("chancellor", "table") else 4
    if not month_rows:
        lines.append(_first_account_line(conn, today_d, state, tid, _tier, counties, est))
    else:
        latest_line, prior_line = _format_month_entry(month_rows, tid, titles_by_id, max_items)
        if scope == "full" and prior_line:
            latest_line = f"{latest_line.rstrip('.')}; {prior_line[0].lower()}{prior_line[1:]}"
        lines.append(latest_line)

    # 4. Works (Steward gets built + active + buildable WORKS; others get active/debts)
    if scope == "counting":
        moves_line = _format_recent_moves(move_rows, 2)
        if moves_line: lines.append(moves_line)
        debts = _debts_parts(state, today, soon_only=True)
        if debts: lines.append("Debts due soon: " + "; ".join(debts[:3]) + ".")
        return _trim_lines(lines, BUDGET_COUNTING)

    if scope == "full":
        wline = _steward_works_line(conn, state, pid, counties)
        if wline: lines.append(wline)
        if steward_cid:
            priv = _steward_private_skim_line(conn, state, steward_cid, titles, today, today_d)
            if priv: lines.append(priv)
        ml = _recent_council_motions_line(conn, state, tid, _home_fort_of(conn, steward_cid) or _home_fort_of(conn, pid))
        if ml: lines.append(ml)

    # 5. Recent non-month LedgerNode entries & render-ride shortfalls
    move_cap = 4 if scope == "full" else 3
    _by_ids = [str(m["lines"][0]["by"]) for m in move_rows[:move_cap] if m.get("lines") and isinstance(m["lines"][0], dict) and m["lines"][0].get("by")]
    moves_line = _format_recent_moves(move_rows, move_cap, _bulk_names(conn, _by_ids))
    if moves_line: lines.append(moves_line)
    ride_line = _render_ride_line(conn, state, pid, counties, today)
    if ride_line: lines.append(ride_line)

    # 6. Standing debts/geld (+ active works for non-steward scopes)
    debts = _debts_parts(state, today, soon_only=False)
    if scope == "full":
        if debts: lines.append("Standing debts: " + "; ".join(debts[:3]) + ".")
    else:
        works = _active_works_parts(counties)
        bits = (["Active works: " + "; ".join(works[:2])] if works else []) + (["Standing debts: " + "; ".join(debts[:2])] if debts else [])
        if bits: lines.append("; ".join(bits) + ".")

    # 7. Who keeps the chest (cases C4) & closed-world anchor
    custody = _custody_line(conn, pid, tid)
    if custody: lines.append(custody)
    lines.append(CLOSED_WORLD_LINE)
    cap = BUDGET_STEWARD if scope == "full" else BUDGET_TABLE if scope == "table" else BUDGET_CHANCELLOR
    return _trim_lines(lines, cap, keep_tail=CLOSED_WORLD_LINE)


# ---------------------------------------------------------------------------
# Role-specific fact helpers
# ---------------------------------------------------------------------------

def _war_threat_lines(conn, pid, today, cap=2):
    """P4: committed realm_knowledge war threats for Spymaster/Marshal (NEVER raw ambitions)."""
    out = []
    try:
        from db import war_warning as ww
        for r in ww.threats_for_player(conn, pid, today)[:cap]:
            att = r.get("attacker_name") or "a neighbour"
            if r["level"] == "sure":
                aim = "your house" if r["target_rel"] == "you" else (r.get("target_name") or f"your {r['target_rel']}")
                cw = r.get("cause_word") or "an old grievance"
                st = "ready to march" if r.get("stage") == "ready" else "gathering men and coin"
                out.append(f"Word reached you that {att} means war upon {aim} over {cw} ({st}).")
            elif r["level"] == "signs":
                out.append(f"Word reached you of signs that {att} is arming for war, aim unknown.")
            else:
                out.append(f"Rumour on the roads says {att} may be arming, aim unknown.")
    except Exception as exc:
        print(f"[finance_facts] war threat lines skipped: {exc}")
    return out


def _weak_neighbour_line(conn, pid, tid, office, today):
    """P4 (Q1): 1 plain opportunity line on a KNOWN+ weaker neighbour."""
    try:
        from db import realm_knowledge as rk, war_engine as we, war_warning as ww
        sv = rk.Survey(conn, pid, today)
        ctx = we.WarContext(conn, today)
        my_str = max(1, ctx.strength(tid))
        lc = (we.lawful_causes(conn) or {}).get("causes") or []
        for c in lc:
            dt = c.get("def_top") or ""
            if dt and sv.tier(dt) >= rk.KNOWN and ctx.strength(dt) <= 0.8 * my_str:
                nm = ww._title_names(conn, [dt]).get(dt, dt)
                return f"Opportunity: {nm} looks weak, and you hold a lawful cause ({ww.cause_words(c.get('cb') or '')}) against them."
        if office == "chancellor":
            from db import officer_missions as om
            for t in (om.eligible_targets(conn, pid, "fabricate_claim") or []):
                t_id = t.get("id") if isinstance(t, dict) else str(t or "")
                top_nb = sv.realm_top(t_id) if t_id else ""
                if top_nb and sv.tier(top_nb) >= rk.KNOWN and ctx.strength(top_nb) <= 0.8 * my_str:
                    nm = ww._title_names(conn, [top_nb]).get(top_nb, top_nb)
                    return f"Opportunity: {nm} looks weak, and the rolls might yield a claim there."
    except Exception as exc:
        print(f"[finance_facts] weak neighbour line skipped: {exc}")
    return ""


def _rising_pressure_lines(conn, state, office):
    """Pillar 1 compact 1-line rising/liege-bankruptcy counsel hook (guarded pre-merge)."""
    out = []
    try:
        from db import risings
        fn_p = getattr(risings, "player_pressure_info", None)
        info = fn_p(conn, state=state) if callable(fn_p) else {}
        fn_a = getattr(risings, "active_player_rising", None)
        pr = fn_a(conn) if callable(fn_a) else (state.get("player_rising") if isinstance(state, dict) else None)
        if office in ("steward", "chancellor") and info.get("liege_bankrupt"):
            out.append(f"Your liege {info.get('liege_name') or 'above you'} is bankrupt and in creditors' hands.")
        if office in ("steward", "marshal", "spymaster"):
            if isinstance(pr, dict) and pr.get("title_name"):
                out.append(f"A {pr.get('kind') or 'noble'} rising stands against {pr['title_name']}; the lord's answer is awaited.")
            elif int(info.get("pressure") or 0) >= 50:
                out.append(f"Discontent in {info.get('top_name') or 'the realm'} runs high and risks a rising.")
    except Exception as exc:
        print(f"[finance_facts] rising pressure hook skipped: {exc}")
    return out[:1]


def _spymaster_intel_lines(conn, state, pid, npc_cid, today):
    """Home watch from council_intel.realm_view() for the seated Spymaster."""
    out = []
    try:
        from db import council_intel as ci
        held = ci._held(conn, pid)
        today_ord = today or ci.today_ord(conn)
        if not held or today_ord <= 0:
            return out
        intel = ci.realm_view(conn, state, pid, held, today_ord)
        sp = intel.get("spymaster")
        if sp and sp.get("cid") == npc_cid and sp.get("at_home"):
            cul = sp.get("culprit")
            if cul and cul.get("cid"):
                cname = cul.get("name") or _char_name(conn, cul["cid"]) or "the steward"
                tname = _title_name(conn, cul.get("title_id"))
                out.append(f"Your watch at home: you have caught {cname} skimming from the coffers of {tname}.")
            worst = sp.get("worst")
            if worst and worst.get("county_id"):
                wname = _loc_name(conn, worst["county_id"])
                take_d = int(worst.get("take_about_d") or 0)
                if take_d > 0:
                    out.append(
                        f"Your watch at home: {wname}'s chain bleeds {worst.get('take_band') or 'some'} coin "
                        f"— roughly {fm.fmt_lsd(take_d)} a month."
                    )
                else:
                    out.append(f"Your watch at home: {wname}'s reeves show no heavy graft this month.")
            claims = sp.get("claims") or []
            if claims:
                cparts = []
                for cl in claims[:2]:
                    cl_name = cl.get("name") or _char_name(conn, cl.get("cid")) or "a claimant"
                    cl_t = _short_title(_title_name(conn, cl.get("title_id")))
                    cl_k = f" ({cl['kind']})" if cl.get("kind") else ""
                    cparts.append(f"{cl_name}{cl_k} on {cl_t}")
                out.append("Your watch at home: claimants against the house — " + "; ".join(cparts) + ".")
        # Unrest watch across held titles (only mention if not quiet)
        unr_bits = []
        for u in intel.get("unrest") or []:
            if u.get("band") and u["band"] != "quiet":
                ut = _short_title(_title_name(conn, u.get("title_id")))
                unr_bits.append(f"{ut} is {u['band']}{_TREND_WORD.get(u.get('trend', 0), '')}")
        if unr_bits:
            out.append("Shire temper: " + "; ".join(unr_bits[:3]) + ".")
    except Exception as exc:
        print(f"[finance_facts] spymaster intel skipped: {exc}")
    return out


def _marshal_lines(conn, state, pid, tid, tier, gold, facts_std, goals, today):
    """Retinue/knight bill, banditry drain bands from council_intel, and standing asks."""
    out = []
    try:
        from db import finance_military as fmil
        mv = fmil.view(conn, state, {"id": tid, "tier": tier, "gold": gold})
        ret = int(mv.get("retinue") or 0)
        in_hall = int(mv.get("in_hall") or 0)
        patrol = int(mv.get("patrol") or 0)
        escort = int(mv.get("escort") or 0)
        drill = str(mv.get("drill") or "none")
        bill_tot = int((mv.get("bill") or {}).get("total") or 0)
        comp_bill = int(mv.get("company_bill") or 0)
        comp_men = int(mv.get("company_men") or 0)
        pos_bits = [f"{in_hall} in hall"]
        if patrol > 0:
            pos_bits.append(f"{patrol} patrolling")
        if escort > 0:
            pos_bits.append(f"{escort} on escort")
        comp_s = f", plus {comp_men} company men" if comp_men > 0 else ""
        out.append(
            f"Arms & pay: {ret} sworn knight(s) ({', '.join(pos_bits)}){comp_s}; "
            f"drill {drill}; monthly military pay {fm.fmt_lsd(bill_tot + comp_bill)}."
        )
    except Exception as exc:
        print(f"[finance_facts] marshal military view skipped: {exc}")
    try:
        from db import council_briefing as cb, manpower as mp
        bits = []
        if sc := cb._seat_county(conn, pid, _held_counties(conn, pid)):
            bits.append(f"levy pool {int((mp.view(conn, state, sc[1]) or {}).get('levy_pool') or 0)} in {sc[2]}")
        deb = [x for x in (state.get("patrol_debriefs") or []) if isinstance(x, dict) and today - 14 <= int(x.get("day") or 0) <= today]
        if deb and deb[-1].get("summary"): bits.append(f"last patrol: {str(deb[-1]['summary']).rstrip('.')}")
        bits.extend(x for x in _office_mission_purse(state, pid, "marshal", today, "watch_supplies, scout_guard") if x)
        if bits: out.append("Levies & patrols: " + "; ".join(bits) + ".")
    except Exception: pass

    try:
        from db import council_intel as ci
        held = ci._held(conn, pid)
        today_ord = today or ci.today_ord(conn)
        if held and today_ord > 0:
            intel = ci.realm_view(conn, state, pid, held, today_ord)
            rbits = []
            for r in (intel.get("banditry") or [])[:3]:
                cname = _loc_name(conn, r.get("county_id"))
                band_w = r.get("band") or "quiet"
                trend_w = _TREND_WORD.get(r.get("trend") or 0, "")
                ex_w = f" ({int(r['exact'])})" if r.get("exact") is not None else ""
                rbits.append(f"{cname} {band_w}{trend_w}{ex_w}")
            if rbits:
                out.append("Roads & banditry: " + "; ".join(rbits) + ".")
    except Exception as exc:
        print(f"[finance_facts] marshal banditry intel skipped: {exc}")

    g = goals.get("marshal")
    if g:
        why = {"banditry_high": "the roads are lawless and no man patrols them",
               }.get(g.get("why"), "the hall is thin of spears")
        out.append(f"You press the lord for men: {why}.")
    if facts_std:
        out.extend(facts_std[:2])
    over = [int(d) for d in (((state.get("overruled") or {}).get(tid) or {})
                             .get("marshal") or [])]
    if len([d for d in over if today - d <= 90]) >= 2:
        out.append("The lord has twice overruled you at the board this season.")
    pol_ = (state.get("policy") or {}).get(tid) or {}
    if int(pol_.get("wage_cap") or 0) > 0:
        out.append("The steward has set a cap on what the sworn men are paid, "
                   "and you think little of it.")
    out.extend(_war_threat_lines(conn, pid, today, cap=1))
    opp = _weak_neighbour_line(conn, pid, tid, "marshal", today)
    if opp:
        out.append(opp)
    out.extend(_rising_pressure_lines(conn, state, "marshal"))
    return out


def _skim_hidden(conn, last):
    """crime-flow FR1 (Neon [2]): the opening skim not yet surfaced is spoken of by no reader
    (finance_matters._opening_hidden, the one gate the docket uses)."""
    if conn is None or not isinstance(last, dict):
        return False
    try:
        from db import finance_matters as _fmx, opening_hook as _ohx
        cid, _cn, blob = _ohx._player_county_blob(conn)
        return _fmx._opening_hidden(last, {cid: blob} if cid else {})
    except Exception:
        return False


def _spymaster_inquiries_line(conn, state, pid, npc_cid, today):
    """Active inquiries (zero culprit leaks), spymaster missions, and 84d discretionary purse."""
    bits, inqs = [], []
    try:
        for crime, acc, raw_d in _rows(conn, "MATCH (k:CaseNode) WHERE k.state = 'inquiry' RETURN k.crime, k.accuser_id, k.detail ORDER BY k.id"):
            try: inq = (json.loads(raw_d or "{}") or {}).get("inquiry") or {}
            except Exception: inq = {}
            if ({acc, inq.get("by"), inq.get("investigator")} | set(inq.get("investigators") or ())) & {pid, npc_cid}:
                inqs.append(str(crime or inq.get("of") or "matter").replace("_", " "))
        if inqs: bits.append(f"{len(inqs)} open inquiry/inquiries ({', '.join(sorted(set(inqs))[:3])})")
    except Exception: pass
    bits.extend(x for x in _office_mission_purse(state, pid, "spymaster", today, "informant_coin") if x)
    return ("Inquiries & purse: " + "; ".join(bits) + ".") if bits else ""

def _chancellor_statecraft_line(conn, state, pid, tid, today):
    """Compact heir, diplomatic letters, active chancellor missions & 84d purse."""
    bits = []
    try:
        h = _one(conn, "MATCH (c:Character)-[r:HEIR_TO]->(t:TitleNode {id: $t}) WHERE coalesce(c.is_dead, false) = false RETURN c.name ORDER BY r.line_of_succession, c.id LIMIT 1", {"t": tid})
        bits.append(f"heir {h[0]}" if h and h[0] else "no heir in succession")
        from db import diplomacy as dip
        pend = [p for p in (dip.pending_for(conn, pid, known_only=True) or []) if p.get("kind") in ("betrothal", "marriage", "alliance", "nap")]
        if pend: bits.append(f"{len(pend)} pending letter(s)")
    except Exception: pass
    bits.extend(x for x in _office_mission_purse(state, pid, "chancellor", today, "scout_envoy") if x)
    return ("Statecraft: " + "; ".join(bits) + ".") if bits else ""

def _fort_souls(conn, fort_id, cols):
    """Living souls sleeping or standing in `fort_id` (keyed by cid)."""
    out = {}
    for pat in ("-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)<-[:SLEEPS_AT]-",
                "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-", "<-[:LOCATED_IN]-"):
        for r in _rows(conn, f"MATCH (f:LocationNode {{id: $f}}){pat}(c:Character) WHERE coalesce(c.is_dead, false) = false RETURN DISTINCT c.id, {cols} ORDER BY c.id", {"f": fort_id}):
            out.setdefault(r[0], r[1:])
    return out

def _physician_lines(conn, pid, fort_id, today):
    """3-4 terse lines of household sick/wounded/visibly-showing pregnant patients (zero oracle leaks)."""
    if not fort_id: return []
    from db import conditions as cond_m, lifecycle_engine as le
    souls, sick, wounded, showing = _fort_souls(conn, fort_id, "c.name, c.temp_traits, c.gender"), [], [], []
    for cid in sorted(souls):
        nm, raw_tt, gen = souls[cid][0] or cid, souls[cid][1], str(souls[cid][2] or "")
        try: items = json.loads(raw_tt or "[]") if isinstance(raw_tt, str) else list(raw_tt or [])
        except Exception: items = []
        for it in (items if isinstance(items, list) else ()):
            if not isinstance(it, dict): continue
            tr, cd = str(it.get("trait") or ""), it.get("cond") if isinstance(it.get("cond"), dict) else {}
            sev, abed = max(1, min(4, int(cd.get("sev") or 1))), (", abed" if cd.get("abed") else "")
            if tr == "Wounded": wounded.append(f"{nm} ({cond_m.WOUND_SEV_NAMES.get(sev, 'wounded')}{abed})")
            elif tr == "Ill": sick.append(f"{nm} ({cond_m.SICK_SEV_NAMES.get(sev, 'ailing')}{abed})")
        if gen.lower().startswith("f"):
            try:
                if (preg := le.pregnancy_of(conn, cid, day_ord=today or None)) and preg.get("shows"): showing.append(f"{nm} (~{int(preg.get('months') or 5)} mo)")
            except Exception: pass
    return _trim_lines([
        f"Household under care ({len(souls)} souls): sick — {', '.join(sick[:4]) or 'none'}; wounded — {', '.join(wounded[:4]) or 'none'}.",
        f"Confinement watch (visibly with child): {', '.join(showing[:4]) or 'none'}.",
        "Physician's craft: tend wounds, chills, and fevers with simples and bed rest.",
    ], BUDGET_ROLE)

def _guard_captain_lines(conn, state, pid, tid, fort_id, today, band, arrears):
    """3-4 terse lines of watch posture, active shift, and gaol count/capacity."""
    lines = []
    try:
        from db import captain as cap_m, dungeon as dg, schedule_model as sm
        trow = _one(conn, "MATCH (g:GameState) RETURN g.current_time")
        hour = int(trow[0] or 600) // 60 if trow else 10
        shift_nm = "dawn (06-14)" if 6 <= hour < 14 else ("day (14-22)" if 14 <= hour < 22 else "night (22-06)")
        guards = [c for c, (rlist,) in sorted(_fort_souls(conn, fort_id, "c.roles").items()) if {str(r).strip().lower() for r in (rlist or ()) if r} & cap_m._GUARD_ROLES] if fort_id else []
        lines.append(f"Watch posture: {cap_m.watch_of(conn, tid, state=state)} [levers: lax/steady/hard]; {sum(1 for c in guards if sm._on_watch(c, hour))}/{len(guards)} guard(s) standing {shift_nm} watch.")
        cap = dg.capacity_of(conn, fort_id, captor=pid, day_ord=today or None) if fort_id else {"held": 0, "effective": 0, "cap": 0, "cells": 0, "status": "normal"}
        lines.append(f"Gaol & cells: {cap['held']} held across {cap['cells']} cell(s) (load {cap['effective']}/{cap['cap']}, {cap['status']}).")
    except Exception as exc: print(f"[finance_facts] guard captain lines skipped: {exc}")
    lines.append(f"Garrison pay: {arrears} month(s) in arrears; the watch grumbles." if arrears > 0 else ("Garrison pay: the chest is thin; keep watch tight." if band == "empty" else "Garrison pay: standing wages paid on the day."))
    return _trim_lines(lines, BUDGET_ROLE)

def _town_head_settlement(conn, npc_cid, pid, roles):
    """Authoritative (sid, sname, stype, cid, cname, sblob) if npc_cid heads a player-held settlement."""
    held_c = {cid: cname for _t, cid, cname, _b in _held_counties(conn, pid)}
    if not held_c: return None
    qs = ["MATCH (c:Character {id: $c})-[:HEADS]->(s:LocationNode)<-[:CONTAINS]-(co:LocationNode {type: 'County'}) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.name, s.type, co.id, s.blob ORDER BY s.id LIMIT 1"]
    if "mayor" in roles:
        qs += ["MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode)<-[:LOCATED_IN]-(c:Character {id: $c}) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.name, s.type, co.id, s.blob ORDER BY s.id LIMIT 1",
               "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(c:Character {id: $c}) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.name, s.type, co.id, s.blob ORDER BY s.id LIMIT 1"]
    for q in qs:
        if (r := _one(conn, q, {"c": npc_cid})) and r[3] in held_c:
            try: sb = json.loads(r[4] or "{}") or {}
            except Exception: sb = {}
            return (r[0], r[1] or r[0], r[2] or "Settlement", r[3], held_c[r[3]], sb if isinstance(sb, dict) else {})
    return None

def _town_mayor_lines(conn, npc_cid, pid, today, tinfo):
    """3-5 terse lines for a Town Mayor/Reeve: dear-goods causes, charter pressure & real lord levers."""
    sid, sname, _st, cid, cname, sblob = tinfo
    lines = []
    try:
        from db import econ, econ_catalog as ec, town_growth as tg, town_liberties as tl
        est = econ.load(conn)
        cty = (est.get("counties") or {}).get(cid) or {}
        band, prices, stock, inds, edicts = str(cty.get("band") or "enough"), cty.get("price") or {}, cty.get("stock") or {}, cty.get("industries") or [], (est.get("edicts") or {}).get(cid) or {}
        has_ind = lambda k: any(i.get("kind") == k and int(i.get("level") or 0) > 0 and not i.get("vacant_since") for i in inds)
        low_grain = float(stock.get("grain_sack", 0) or 0) < 5 or band in ("lean", "dearth", "famine")
        causes = []
        for _p, _m, g in sorted(((0 if g in ("bread_batch", "ale_cask", "flour_sack", "grain_sack") else 1, -float(m or 1), g) for g, m in prices.items() if g in ec.GOODS and float(m or 1) >= 1.6))[:3]:
            why = []
            if g in ("bread_batch", "flour_sack"):
                if low_grain: why.append("short grain")
                if g == "bread_batch" and float(stock.get("flour_sack", 0) or 0) < 3: why.append("short flour")
                if g == "bread_batch" and not has_ind("bakery"): why.append("no active bakery")
                if not has_ind("mill"): why.append("no active mill")
                if g == "bread_batch" and int(edicts.get("assize") or 0) > today: why.append("bread assize squeezing bakers")
            elif g == "ale_cask":
                if low_grain: why.append("short grain")
                if not has_ind("brewery"): why.append("no active brewery")
            if int(cty.get("ravaged_week") or 0) and (today // 7 - int(cty["ravaged_week"])) <= 13: why.append("recent ravaging")
            causes.append(f"{ec.good_name(g)} dear ({', '.join(why) if why else 'tight supply'})")
        lines.append(f"Town of {sname} ({cname}): county stores {band}; {'; '.join(causes) if causes else 'market prices steady'}.")
        held_l = sorted(tl.held_keys(conn, sid) or ())
        lacking = [k for k in ("market", "fair", "reeve", "farm") if k not in held_l]
        ref = [k for k in lacking if int(tl.refused_day(conn, sid, k) or 0) > 0]
        f_iss = (["burnt quarters"] if sblob.get("burnt_quarter") else []) + ([f"{len(u)} unhoused"] if (u := tg.unhoused(conn, sid, sblob)) else [])
        ref_s, iss_s = ", ".join(ref), ", ".join(f_iss)
        lines.append(f"Charters & guilds: holds {', '.join(held_l) or 'none'}; sought: {', '.join(lacking) or 'none'}{f' (refused: {ref_s})' if ref_s else ''}{f'; strain: {iss_s}' if iss_s else ''}.")
        lines.append("Lord's levers: works (mill/bakery/brewery/granary/market_charter/town_walls), town_relief, set_tax, barn_sales, food edicts, or liberty charter.")
    except Exception as exc: print(f"[finance_facts] town mayor lines skipped: {exc}")
    try:
        from db import render_ride as rr
        if rl := (rr.reeve_lines(conn, npc_cid) or []): lines.append(rl[0])
    except Exception: pass
    return _trim_lines(lines, BUDGET_ROLE)


def _chancellor_audit_lines(state, tid, conn=None):
    """Audit findings & active audit state for the Chancellor."""
    out = []
    last = (state.get("audit_last") or {}).get(tid) or {}
    if last.get("found") and _skim_hidden(conn, last):
        pass                    # his Day-2 count is his to bring on Day 3, not to muse on before
    elif last.get("found"):
        out.append(
            f"Your audit of the rolls found {fm.fmt_lsd(int(last.get('total_pence') or 0))}"
            " gone from the chest by the steward's hand."
        )
    elif last and last.get("clean"):
        out.append("Your last audit of the rolls found them clean.")
    if (state.get("audit") or {}).get(tid):
        out.append("You are in the middle of auditing the steward's rolls.")
    return out


# ---------------------------------------------------------------------------
# Public API 2: chest_facts() (backwards-compatible + formal_council)
# ---------------------------------------------------------------------------

def chest_facts(conn, npc_cid, npc_room=None, player_id=None, formal_council: bool = False):
    """Tiered ledger & fiscal facts for `npc_cid`, or [].

    Backwards-compatible with existing 2-arg `(conn, npc_cid)` and 3-arg
    `(conn, npc_cid, npc_room)` callers; pass `formal_council=True` when the
    speaker is seated at the player's formal council table.
    """
    try:
        from db import finance_engine as fe, finance_policy as pol
    except Exception:
        return []
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, c.name", {"c": npc_cid})
    if not row:
        return []
    roles = {str(r).strip().lower().replace(" ", "_") for r in (row[0] or [])}
    office = _resolve_office(roles)
    sworn = bool(roles & SWORN_TOKENS)

    pid = player_id or _player_id(conn)
    if not pid or npc_cid == pid:
        return []

    council_of, serves_cid = _char_service(conn, npc_cid)
    # Never leak player books to a foreign ruler's sworn councillor.
    if council_of and council_of != pid:
        return []

    town_info = _town_head_settlement(conn, npc_cid, pid, roles) if not office else None
    if not office and not sworn and not formal_council and not town_info:
        return []

    state = fe._load_state(conn)
    titles = _player_titles(conn, pid)
    if not titles:
        return []
    today = _today(conn)

    if town_info and not formal_council:
        return _town_mayor_lines(conn, npc_cid, pid, today, town_info)

    belongs = _belongs_to_player(conn, npc_cid, pid, office, council_of, serves_cid, state, titles)
    if not belongs:
        if formal_council:
            return ledger_lines(conn, pid, scope="table")
        return []

    tid, _tname, tier, gold = _top_title(titles)
    est = int((state.get("expenses_est") or {}).get(tid, 0))
    band = pol.treasury_band(gold, est) if est > 0 else None
    arrears = int((state.get("arrears") or {}).get(tid, 0))
    facts_std = (state.get("facts") or {}).get(tid) or []
    goals = (state.get("officer_goals") or {}).get(tid) or {}

    # 1. Steward: full live ledger + works + baseline + standing ask + 3rd-person tidings + anchor
    if office == "steward":
        base = ledger_lines(conn, pid, scope="full", steward_cid=npc_cid)
        extras = []
        g = goals.get("steward")
        if g and g.get("kind") == "start_work":
            try:
                from db import finance_matters as _fmat
                _wn = _fmat._work_name((g.get("args") or {}).get("key")).lower()
                extras.append(f"You would have the lord begin the {_wn} — the chest can bear it.")
            except Exception as exc:
                print(f"[finance_facts] steward goal skipped: {exc}")
        for t_ in (state.get("tidings") or [])[-2:]:
            if t_:
                extras.append(f"Lately: {_lord_pov(t_)}.")
        extras.extend(_rising_pressure_lines(conn, state, "steward"))
        if CLOSED_WORLD_LINE in base:
            body = [l for l in base if l != CLOSED_WORLD_LINE]
            return _trim_lines(body + extras + [CLOSED_WORLD_LINE], BUDGET_STEWARD, keep_tail=CLOSED_WORLD_LINE)
        return _trim_lines(base + extras, BUDGET_STEWARD)

    # 2. Chancellor: exact ledger summary + audit state + statecraft + closed-world anchor
    if office == "chancellor":
        base = ledger_lines(conn, pid, scope="chancellor")
        audit = _chancellor_audit_lines(state, tid, conn)
        body = [l for l in base if l != CLOSED_WORLD_LINE]
        extras = _rising_pressure_lines(conn, state, "chancellor")
        sc_line = _chancellor_statecraft_line(conn, state, pid, tid, today)
        if sc_line: extras.append(sc_line)
        opp = _weak_neighbour_line(conn, pid, tid, "chancellor", today)
        if opp:
            extras.append(opp)
        # Place audit findings right after coffers + latest account so they are never trimmed.
        merged = body[:2] + audit + extras + body[2:]
        if CLOSED_WORLD_LINE in base:
            merged.append(CLOSED_WORLD_LINE)
        return _trim_lines(merged, BUDGET_CHANCELLOR_AUDIT, keep_tail=CLOSED_WORLD_LINE)

    # 3. Spymaster: spy_staff lines (first!) + threats + inquiries/purse + council_intel home watch
    if office == "spymaster":
        lines = []
        try:
            from db import spy_staff as _sp
            lines.extend(_sp.spymaster_prompt_facts(conn, state, npc_cid, today))
        except Exception as exc:
            print(f"[finance_facts] spymaster facts skipped: {exc}")
        lines.extend(_war_threat_lines(conn, pid, today, cap=2))
        inq_l = _spymaster_inquiries_line(conn, state, pid, npc_cid, today)
        if inq_l: lines.append(inq_l)
        lines.extend(_rising_pressure_lines(conn, state, "spymaster"))
        lines.extend(_spymaster_intel_lines(conn, state, pid, npc_cid, today))
        if band == "empty" and not any("chest" in l for l in lines):
            lines.append("Everyone in the hall knows the chest is empty: tallow, not wax, and thin ale.")
        if formal_council:
            role_part = _trim_lines(lines, 5)
            table_part = ledger_lines(conn, pid, scope="table")
            return _trim_lines(role_part + table_part, len(role_part) + BUDGET_TABLE, keep_tail=CLOSED_WORLD_LINE)
        return _trim_lines(lines, BUDGET_SPYMASTER)

    # 4. Marshal / Constable / Castellan: military pay + levies/patrols + banditry + asks
    if office in ("marshal", "constable", "castellan"):
        lines = _marshal_lines(conn, state, pid, tid, tier, gold, facts_std, goals, today)
        if band == "empty" and not any("chest" in l for l in lines):
            lines.append("Everyone in the hall knows the chest is empty: tallow, not wax, and thin ale.")
        if formal_council:
            role_part = _trim_lines(lines, 5)
            table_part = ledger_lines(conn, pid, scope="table")
            return _trim_lines(role_part + table_part, len(role_part) + BUDGET_TABLE, keep_tail=CLOSED_WORLD_LINE)
        return _trim_lines(lines, BUDGET_MARSHAL)

    if office == "chaplain":
        try:
            from db import council_briefing as _cb
            acts = [a for a in (state.get("office_actions") or []) if isinstance(a, dict) and today - 14 <= int(a.get("day") or 0) <= today]
            lines = _cb.chaplain_portfolio(conn, pid, today, state, acts)
        except Exception: lines = []
        if formal_council:
            tp = ledger_lines(conn, pid, scope="table")
            return _trim_lines(lines[:3] + tp, len(lines[:3]) + BUDGET_TABLE, keep_tail=CLOSED_WORLD_LINE)
        return _trim_lines(lines, 6)

    if office == "physician":
        lines = _physician_lines(conn, pid, _home_fort_of(conn, npc_cid) or _home_fort_of(conn, pid), today)
        return _trim_lines(lines + ledger_lines(conn, pid, scope="table"), len(lines) + BUDGET_TABLE, keep_tail=CLOSED_WORLD_LINE) if formal_council else lines

    if office == "guard_captain":
        lines = _guard_captain_lines(conn, state, pid, tid, _home_fort_of(conn, npc_cid) or _home_fort_of(conn, pid), today, band, arrears)
        return _trim_lines(lines + ledger_lines(conn, pid, scope="table"), len(lines) + BUDGET_TABLE, keep_tail=CLOSED_WORLD_LINE) if formal_council else lines

    # 5. Master of Works: treasury affordability line alongside foreman.works_lines (+ Table Roll in council)
    if office == "master_of_works":
        lines = []
        bword = band or pol.treasury_band(gold, est)
        bill_s = f"; est. monthly bills are {fm.fmt_lsd(est)}" if est > 0 else ""
        lines.append(f"The lord's chest holds {fm.fmt_lsd(gold)} ({bword}{bill_s}).")
        if arrears > 0:
            lines.append(f"The household's wages stand {arrears} month(s) in arrears.")
        if formal_council:
            table_part = ledger_lines(conn, pid, scope="table")
            return _trim_lines(table_part, BUDGET_TABLE, keep_tail=CLOSED_WORLD_LINE)
        return _trim_lines(lines, BUDGET_WORKS)

    # 6. Counting-room staff (WITNESS_ROLES: seneschal, chamberlain, clerk, pantler, butler)
    if office in COUNTING_ROLES:
        if formal_council:
            return ledger_lines(conn, pid, scope="table")
        return ledger_lines(conn, pid, scope="counting")

    # 7. Sworn men (not holding an office)
    if sworn:
        lines = []
        if arrears > 0:
            lines.append("You have not been paid this month; the hall sits sullen over it.")
        elif band == "rich":
            lines.append("The lord pays well and on the day; the hall is content.")
        if band == "empty" and not any("chest" in l for l in lines):
            lines.append("Everyone in the hall knows the chest is empty: tallow, not wax, and thin ale.")
        if formal_council:
            table_part = ledger_lines(conn, pid, scope="table")
            return _trim_lines(lines[:2] + table_part, 2 + BUDGET_TABLE, keep_tail=CLOSED_WORLD_LINE)
        return _trim_lines(lines, BUDGET_SWORN)

    # 8. Seated non-officer councillor at a formal council (e.g. Chaplain, adult kin)
    if formal_council:
        return ledger_lines(conn, pid, scope="table")

    return []


def officer_portfolio(conn, npc_cid, npc_room=None, player_id=None, formal_council: bool = False):
    """Wave 2 prompt entry: return (section_header, lines); Chaplain always uses THE FAITH & PARISHES."""
    lines = chest_facts(conn, npc_cid, npc_room=npc_room, player_id=player_id, formal_council=formal_council)
    if not lines: return "", []
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": npc_cid})
    roles = {str(r).strip().lower().replace(" ", "_") for r in ((row[0] if row else None) or [])}
    office = _resolve_office(roles)
    if office == "chaplain": return FAITH_PARISHES_HEADER, lines
    if not formal_council:
        if office in PORTFOLIO_HEADERS: return PORTFOLIO_HEADERS[office], lines
        if not office and (pid := player_id or _player_id(conn)) and _town_head_settlement(conn, npc_cid, pid, roles): return PORTFOLIO_HEADERS["town_mayor"], lines
    return CHEST_HEADER, lines


# ---------------------------------------------------------------------------
# Public API 3: fiscal_table_fact() for council_division.table_facts()
# ---------------------------------------------------------------------------

def work_alternatives_line(conn, pid, county_id, exclude_key=None, cap=4):
    """'Other works the county could begin instead: X (cost, N weeks); ...' for `county_id`."""
    if not (pid and county_id): return ""
    try:
        from db import finance_engine as fe, towns_book as tb
        startable, _e = _startable_works(conn, fe._load_state(conn), pid, tb._seal(conn, pid, county_id) or "", county_id)
        offers = sorted(((int(w.get("cost_d") or 0), w) for k, w in startable.items()
                         if k != exclude_key and (w.get("ok") or w.get("reason") == "short_coin")),
                        key=lambda cw: (cw[0], str(cw[1].get("name") or "")))
        bits = [f"{w.get('name')} ({fm.fmt_lsd(c)}, {int(w.get('weeks') or 0)} weeks{'' if w.get('ok') else ', beyond the chest now'})" for c, w in offers[:cap]]
        return ("Other works the county could begin instead: " + "; ".join(bits) + ".") if bits else ""
    except Exception as exc:
        print(f"[finance-facts] the other works of {county_id} unread: {exc}"); return ""


def fiscal_table_fact(conn, player_id, spec=None):
    """Concise 1-line factual treasury & affordability summary for a fiscal council
    motion, or '' for non-fiscal motions."""
    # Allow defensive 2-arg call (conn, spec) as well as canonical (conn, player_id, spec).
    if spec is None and isinstance(player_id, dict):
        spec, player_id = player_id, None
    if not isinstance(spec, dict):
        return ""
    kind = str(spec.get("kind") or "")
    if kind not in FISCAL_MOTION_KINDS:
        return ""
    try:
        from db import finance_engine as fe, finance_policy as pol
    except Exception:
        return ""

    pid = player_id or _player_id(conn)
    if not pid:
        return ""
    titles = _player_titles(conn, pid)
    if not titles:
        return ""

    state = fe._load_state(conn)
    args = spec.get("args") or {}
    titles_by_id = {t[0]: t for t in titles}

    # Resolve target title: explicit title_id -> county_id's title -> top title.
    target = None
    if args.get("title_id") and args["title_id"] in titles_by_id:
        target = titles_by_id[args["title_id"]]
    elif args.get("county_id"):
        for ctid, cid, _cname, _b in _held_counties(conn, pid):
            if cid == args["county_id"] and ctid in titles_by_id:
                target = titles_by_id[ctid]
                break
    if target is None:
        target = _top_title(titles)

    tid, _tname, _tier, gold = target
    est = int((state.get("expenses_est") or {}).get(tid, 0))
    band = pol.treasury_band(gold, est) if est > 0 else pol.treasury_band(gold, 0)
    arrears = int((state.get("arrears") or {}).get(tid, 0))

    month_rows, _ = _fetch_ledgers(conn, [tid])
    net_s = ""
    if month_rows:
        net_s = f", last account net {_fmt_signed(month_rows[0]['net'])}"
    bill_s = f", monthly bills ~{fm.fmt_lsd(est)}" if est > 0 else ""
    arr_s = f", wages {arrears} mo in arrears" if arrears > 0 else ""
    head = f"The chest holds {fm.fmt_lsd(gold)} ({band}{bill_s}{net_s}{arr_s})."

    detail = ""
    try:
        if kind in ("start_work", "build_walls"):
            from db import finance_works as fw, finance_matters as fmat
            wkey = "walls" if kind == "build_walls" else str(args.get("key") or "")
            wspec = fw.WORKS.get(wkey) or {}
            wname = fmat._work_name(wkey)
            cost_d = int(wspec.get("cost_d") or 0)
            weeks = int(wspec.get("weeks") or 0)
            inst_d = int(wspec.get("inst_d") or 0)
            if cost_d > 0:
                inst_s = f" ({fm.fmt_lsd(inst_d)} first instalment)" if 0 < inst_d < cost_d else ""
                need = inst_d if inst_d > 0 else cost_d
                can_s = "the chest can meet it" if gold >= need else "the chest falls short"
                detail = f"The {wname} costs {fm.fmt_lsd(cost_d)} over {weeks} weeks{inst_s}; {can_s}."
            if kind == "start_work":
                # what it takes, as the works system has it (Carbon review 11-22: the
                # closed-world line below must not deny materials the work needs)
                _mat_words = {"stone_load": "loads of stone", "timber_load": "loads of timber",
                              "iron_bar": "bars of iron", "cloth_bolt": "bolts of cloth"}
                _mats = [f"about {int(u)} {_mat_words.get(g, g.replace('_', ' '))}"
                         for g, u in sorted((fw.WORK_MATERIALS.get(wkey) or {}).items())
                         if int(u) > 0]
                if _mats:
                    detail = (f"{detail} " if detail else "") + (
                        "It takes " + ", ".join(_mats[:-1])
                        + (" and " if len(_mats) > 1 else "") + _mats[-1] + ".")
                where_text = fmat.start_site(conn, state, args, pid)[0]
                _alt = work_alternatives_line(conn, pid, args.get("county_id"), wkey)
                if _alt:
                    detail = (f"{detail} " if detail else "") + _alt
                if where_text:      # the site the works system resolves, and no other
                    detail = (f"{detail} " if detail else "") + f"It would stand {where_text}.\n"
                    detail += ("This is the whole of the plan as it stands: invent no other "
                               "site, material or plan beyond what is set out here.")

        elif kind == "take_loan":
            from db import finance_loans as fl
            ckind = str(args.get("creditor_kind") or args.get("kind") or "")
            principal = int(args.get("principal_d") or 0)
            who = fl.KIND_WORD.get(ckind, ckind or "a creditor")
            if args.get("for_work_key"):
                qbps = int((getattr(fl, "PROJECT_QUARTER_BPS", {}) or {}).get(ckind, 0))
                terms = f"{qbps / 100.0:g}%/quarter over 12 months" if qbps > 0 else "12-month project loan"
            else:
                rate = float(fl.MONTHLY_RATE.get(ckind, 0.0))
                if rate > 0:
                    terms = f"{rate * 100:g}%/month" + (" (usury)" if ckind == "moneylender" else "")
                elif ckind == "abbey":
                    terms = f"no interest, {int(fl.GIFT_RATE * 100)}% gift on clearance"
                elif ckind == "neighbour":
                    terms = "no interest, muster favour owed"
                else:
                    terms = "no interest"
            owed_tot = sum(
                int((sch or {}).get("amount") or 0)
                for sch in (state.get("loan_sched") or {}).values()
                if int((sch or {}).get("amount") or 0) > 0
            )
            owed_s = f"; existing debt {fm.fmt_lsd(owed_tot)}" if owed_tot > 0 else ""
            amt_s = f"{fm.fmt_lsd(principal)} " if principal > 0 else ""
            due_s = ""
            if not args.get("for_work_key"):
                # crime-flow B3: when it falls due (finance_loans.offer's own day_due)
                try:
                    from db import opening_works as _ow
                    due_w = _ow._date_words(fl.next_quarter_day(int(fl._today(conn))))
                    due_s = (f"; repaid in {fl.INSTALMENTS} instalments, the first due by the "
                             f"quarter day{(', ' + due_w) if due_w else ''}")
                except Exception:
                    due_s = ""
            detail = f"Borrowing {amt_s}from {who} ({terms}{owed_s}{due_s})."

        elif kind == "repay_loan":
            lkey = str(args.get("loan_key") or "")
            pence = int(args.get("pence") or 0)
            rec = dict((state.get("loans") or {}).get(lkey) or {})
            rec.update((state.get("loan_sched") or {}).get(lkey) or {})
            bal = int(rec.get("amount") or 0)
            who = rec.get("creditor_name") or "the creditor"
            missed = lkey in (state.get("loan_missed") or {})
            pay = pence if pence > 0 else bal
            if pay > 0:
                can_s = "the chest covers it" if gold >= pay else "the chest falls short"
                due_s = ", PAST DUE" if missed else ""
                detail = f"Repaying {fm.fmt_lsd(pay)} to {who} (balance {fm.fmt_lsd(bal)}{due_s}); {can_s}."

        elif kind == "set_tax":
            cur = (state.get("tax") or {}).get(tid, "customary")
            nxt = str(args.get("rate") or "customary")
            detail = f"Render rate stands {cur}; this sets it {nxt} from the next account."
            # crime-flow B3: what it moves the seat county's coin render by, a month
            try:
                from db import opening_works as _ow
                cty = next((c for ct, c, _n, _b in _held_counties(conn, pid) if ct == tid), "")
                if cty and nxt != cur:
                    from db import finance_loans as _fl0
                    dd = _ow.tax_delta(conn, state, tid, cty, nxt, int(_fl0._today(conn)))
                    if dd:
                        detail += (f" About {fm.fmt_lsd(abs(dd))} {'more' if dd > 0 else 'less'} "
                                   f"a month from that county.")
            except Exception:
                pass

        elif kind == "set_policy":
            cur_p = pol.policy_of(state, tid)
            changes = [f"{k} -> {v}" for k, v in sorted(args.items()) if k != "title_id"]
            chg_s = f"; proposed: {', '.join(changes)}" if changes else ""
            detail = (
                f"Current keeping: table {cur_p.get('table', 'customary')}, "
                f"repairs {cur_p.get('repairs', 'customary')}, alms {cur_p.get('alms', 'customary')}{chg_s}."
            )
            # crime-flow B3: what a new table moves the household's monthly bill by
            if args.get("table") in pol.TABLE_BOARD_MULT:
                try:
                    from db import opening_works as _ow
                    from db import finance_loans as _fl1
                    dd = _ow.table_delta(conn, state, pid, tid, str(args["table"]), int(_fl1._today(conn)))
                    if dd:
                        detail += (f" A {args['table']} table: board and lights about "
                                   f"{fm.fmt_lsd(abs(dd))} {'more' if dd > 0 else 'less'} a month, "
                                   f"from the next account.")
                except Exception:
                    pass

        elif kind == "tallage":
            from db import council_intel as ci
            cid = str(args.get("county_id") or "")
            cname = _loc_name(conn, cid) if cid else "the county"
            uband = ci.unrest_band(int((state.get("unrest") or {}).get(tid, 0)))
            detail = f"Tallage on {cname} (temper: {uband}; unrest rises by {pol.TALLAGE_UNREST})."
            # crime-flow B3: what it would bring in now (a month's coin render, no more than the folk hold)
            if cid:
                try:
                    from db import opening_works as _ow
                    from db import finance_loans as _fl2
                    got, _ask = _ow.tallage_sum(conn, state, tid, cid, int(_fl2._today(conn)))
                    detail += f" It would bring in about {fm.fmt_lsd(got)} now."
                except Exception:
                    pass

        elif kind == "audit":
            from db import finance_audit as fa
            last = (state.get("audit_last") or {}).get(tid) or {}
            prev_s = ""
            if last.get("found") and _skim_hidden(conn, last):
                pass
            elif last.get("found"):
                prev_s = f"; prior audit found {fm.fmt_lsd(int(last.get('total_pence') or 0))} missing"
            elif last and last.get("clean"):
                prev_s = "; prior audit found the rolls clean"
            detail = f"An audit takes {fa.AUDIT_DAYS} days{prev_s}."

        elif kind == "pay_geld":
            pend = (state.get("geld") or {}).get("pending") or {}
            amt = int(pend.get("amount") or 0)
            if amt > 0:
                can_s = "the chest can pay it" if gold >= amt else "the chest falls short"
                pled_s = " (pled)" if pend.get("pled") else ""
                detail = f"King's geld demand stands at {fm.fmt_lsd(amt)}{pled_s}; {can_s}."

        elif kind == "buy_cargo":
            from db import econ_catalog as ec
            offers = (state.get("lifeline_offers") or {})
            oid = str(args.get("offer_id") or args.get("id") or "")
            offer = offers.get(oid) if oid else None
            if not offer:
                for _k, o in sorted(offers.items()):
                    if isinstance(o, dict) and o.get("state") == "open" and o.get("title_id") == tid:
                        offer = o
                        break
            if isinstance(offer, dict):
                gname = ec.good_name(offer.get("good") or "")
                units = float(offer.get("units") or 0)
                total_d = int(round(units * int(offer.get("unit_d") or 0)))
                can_s = "the chest can cover it" if gold >= total_d else "the chest covers only part"
                detail = f"Foreign cargo of {gname} ({units:g} lots) asks {fm.fmt_lsd(total_d)}; {can_s}."
            elif args.get("good") and int(args.get("total_d") or args.get("cost_d") or 0) > 0:
                gname = ec.good_name(str(args["good"]))
                total_d = int(args.get("total_d") or args.get("cost_d") or 0)
                can_s = "the chest can cover it" if gold >= total_d else "the chest covers only part"
                detail = f"Foreign cargo of {gname} asks {fm.fmt_lsd(total_d)}; {can_s}."
    except Exception as exc:
        print(f"[finance_facts] fiscal_table_fact detail skipped ({kind}): {exc}")

    return f"{head} {detail}".strip()
