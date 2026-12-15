"""
purse.py — the ONE coin primitive (Living Inn epic, phase F).

Every coin that moves between two holders goes through transfer(). An
endpoint is a small tuple naming a holder, or None:

    ("char", cid)        Character.gold   (integer silver pence)
    ("title", title_id)  TitleNode.gold   (+ a LedgerNode, see below)
    ("till", struct_id)  LocationNode.blob['shop']['till']
    ("folk", county_id)   the county's common folk's purse (econ_state counties[id]
                         ["folk_d"], integer pence; scarcity v2.15 B)
    ("church", county_id) the county's parish / church fabric purse (econ_state
                         counties[id]["church_d"]; scarcity v2.15 B)
    None                 coin that leaves (or enters) the world: a supper
                         bought from nobody in particular, a mint

transfer() returns the pence ACTUALLY moved. A source that cannot cover the
sum moves nothing (partial=False) or whatever it has (partial=True); no
holder is ever driven below zero. Integer pence only, no LLM, no events, no
schema.

Every precondition is checked BEFORE the first write (the source exists and
can cover it, the destination exists), so a refused or short transfer never
burns coin. Writes are plain sequential statements, never an explicit
BEGIN/COMMIT: the live connection is shared, and a transaction opened here
could swallow another thread's statements.

THE TITLE ENDPOINT is a LEDGER fact, not loose coin: it writes one LedgerNode
in the shape finance_engine.treasury_move and justice_engine._fine_to_title
write — id "led|<title>|<day_ord>|<kind>|<seq or key>", fields
(title_id, day, kind, net, lines=[{label, amount}]) — with `net` and the line
amount signed from the TITLE's side (+ when the title gains), like a fine, the
monthly account and the geld. kind is always "purse"; the line label is `why`.
`key` makes the id caller-chosen, as a case id is for a fine: a transfer whose
ledger id already exists is a REPLAY and moves nothing (returns 0), so a
crash-replayed pass cannot pay twice. Without a key the id takes the next free
sequence number for that title, day and kind. A world that predates
LedgerNode still gets the gold (the ledger write is best-effort, as in
_fine_to_title).

THE TILL ENDPOINT reads the shop blob FRESH, changes only blob['shop']['till'],
and saves the whole blob back. WARNING: a caller already holding a trade_engine
ctxt (shop_of's dict, whose "blob" is rewritten WHOLE by _save_blob) must NOT
also use a till endpoint in the same operation: whichever write lands second
clobbers the other (the ctxt's stale till overwrites ours, or ours is lost
when the ctxt is saved after). trade_engine.buy/sell/stand_round hold a ctxt,
so they keep their own till handling and use purse only for the Character
side. A till is only ever opened by trade_engine.shop_of (it seeds the stock
and the till together); an unopened shop has no till here, and the transfer
moves nothing.
"""
import datetime
import json
import re

CHAR = "char"
TITLE = "title"
TILL = "till"
FOLK = "folk"        # a county's common folk (econ_state counties[id]["folk_d"])
CHURCH = "church"    # a county's church fabric (econ_state counties[id]["church_d"])
BOX = "box"          # a soul's strongbox: the `coin` of ItemNode box_<cid> (db/strongbox.py, cases C2b-2)
_KINDS = (CHAR, TITLE, TILL, FOLK, CHURCH, BOX)
# THE FOLK/CHURCH ENDPOINTS live in the econ state, not the graph (scarcity v2.15 B): the caller
# passes the econ state it already holds as `econ_st=` so the credit lands in the SAME dict it
# saves later (a second load/save here would be clobbered by the caller's own save). With no
# `econ_st` the purse loads and saves the econ state itself - only for a caller that holds none.
_COUNTY_KEY = {FOLK: "folk_d", CHURCH: "church_d"}

LEDGER_KIND = "purse"
# The rolls' words for the movements whose `why` is a code (the folk's month, econ_step.settle_folk_month):
# the code stays the money_flows reason; the book shows a line a steward would write.
WHY_WORDS = {
    "folk_wage": "Wages to the county's craftsmen and labourers",
    "folk_board": "The town's bread and board, bought from the stores",
    "folk_comforts": "Household goods sold to the town",
    "church_alms": "Alms from the parish",
}


def ledger_label(why):
    """The line a title's rolls show for `why`: its WHY_WORDS entry, a code spelt out in words, or the
    sentence the caller already wrote."""
    w = str(why or "")
    if w in WHY_WORDS:
        return WHY_WORDS[w]
    if re.fullmatch(r"[a-z]+(_[a-z]+)+", w):
        w = w.replace("_", " ")
        return w[:1].upper() + w[1:]
    return w


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _endpoint(ep):
    """Validate an endpoint tuple. None passes through (the world)."""
    if ep is None:
        return None
    try:
        kind, ident = ep
    except (TypeError, ValueError):
        raise ValueError(f"purse endpoint must be (kind, id) or None, got {ep!r}")
    if kind not in _KINDS:
        raise ValueError(f"unknown purse endpoint kind {kind!r}")
    return (kind, ident)


def _till_blob(conn, structure_id):
    from db import trade_engine as te    # lazy: trade_engine imports this module
    return te._load_blob(conn, structure_id)


def _read(conn, ep, econ_st=None):
    """(exists, pence) for one endpoint. A till that was never opened (no
    blob['shop']['till']) does not exist; a folk/church purse exists when its county does."""
    kind, ident = ep
    if kind in _COUNTY_KEY:
        c = ((econ_st or {}).get("counties") or {}).get(ident)
        if not isinstance(c, dict):
            return False, 0
        return True, max(0, int(c.get(_COUNTY_KEY[kind]) or 0))
    if kind == CHAR:
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.gold, 0)", {"id": ident})
    elif kind == TITLE:
        row = _one(conn, "MATCH (t:TitleNode {id: $id}) "
                         "RETURN coalesce(t.gold, 0)", {"id": ident})
    elif kind == BOX:
        from db import strongbox
        b = strongbox.read_box(conn, ident)
        return (b is not None), (max(0, int(b.get("coin") or 0)) if b else 0)
    else:
        shop = (_till_blob(conn, ident) or {}).get("shop")
        if not isinstance(shop, dict) or "till" not in shop:
            return False, 0
        return True, max(0, int(shop.get("till") or 0))
    if not row:
        return False, 0
    return True, int(row[0] or 0)


def balance(conn, ep, econ_st=None):
    """Pence held at an endpoint (0 when it does not exist). A folk/church endpoint reads
    `econ_st` (the caller's econ state), loading the saved one when none is passed."""
    ep = _endpoint(ep)
    if ep is None:
        return 0
    if ep[0] in _COUNTY_KEY and econ_st is None:
        from db import econ
        econ_st = econ.load(conn)
    return _read(conn, ep, econ_st)[1]


def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if hasattr(d, "date"):
        d = d.date()
    return d.toordinal()


def _ledger_id(conn, title_id, day_ord, key):
    if key is not None:
        return f"led|{title_id}|{day_ord}|{LEDGER_KIND}|{key}"
    n = 0
    try:
        row = _one(conn, "MATCH (l:LedgerNode) WHERE l.title_id = $t AND "
                         "l.day = $d AND l.kind = $k RETURN count(l)",
                   {"t": title_id, "d": int(day_ord), "k": LEDGER_KIND})
        n = int(row[0]) if row else 0
    except Exception:
        n = 0
    while True:
        n += 1
        led_id = f"led|{title_id}|{day_ord}|{LEDGER_KIND}|{n}"
        if not _ledger_exists(conn, led_id):
            return led_id


def cited_ledger_ids(conn):
    """Ids of the LedgerNodes a CaseNode cites (CaseNode.detail JSON 'ledger_ids'), and those an
    UNDOOMED crime's trail records (cases C3: Deed.trail_data record.ledger_ids — the evidence must
    outlive the books' pruning until someone notices), sorted: finance_engine's age-pruning keeps
    them. Each source is read in its own guard: a world without the case table or the trail
    column loses only that source, never the other's ids."""
    out = set()
    try:
        res = conn.execute("MATCH (k:CaseNode) WHERE k.detail CONTAINS 'ledger_ids' "
                           "RETURN k.detail ORDER BY k.id")
        while res.has_next():
            try:
                d = json.loads(res.get_next()[0] or "{}")
            except (TypeError, ValueError):
                continue
            ids = d.get("ledger_ids") if isinstance(d, dict) else None
            out.update(str(i) for i in (ids or ()) if i)
    except Exception:
        pass
    try:
        res = conn.execute("MATCH (d:Deed) WHERE d.trail_data <> '' AND d.trail_data CONTAINS 'ledger_ids' "
                           "AND d.punishment = '' AND coalesce(d.absolved, false) = false "
                           "RETURN d.trail_data ORDER BY d.id")
        while res.has_next():
            try:
                t = json.loads(res.get_next()[0] or "{}")
            except (TypeError, ValueError):
                continue
            rec = (t.get("record") or {}) if isinstance(t, dict) else {}
            out.update(str(i) for i in (rec.get("ledger_ids") or ()) if i)
    except Exception:
        pass
    return sorted(out)


def keyed_ledger_id(title_id, day_ord, key):
    """The id a KEYED title transfer writes (transfer(..., key=key, day_ord=day_ord)): a trail
    (cases C3) cites the line it left. Check `ledger_exists` before citing it — a transfer that
    moved nothing wrote no line."""
    return f"led|{title_id}|{int(day_ord)}|{LEDGER_KIND}|{key}"


def ledger_exists(conn, led_id):
    return _ledger_exists(conn, led_id)


def _ledger_exists(conn, led_id):
    try:
        return bool(_one(conn, "MATCH (l:LedgerNode {id: $id}) RETURN l.id",
                         {"id": led_id}))
    except Exception:
        return False        # a pre-finance world has no ledger table


def _write(conn, ep, delta, why, day_ord, key, econ_st=None, by="", countersigned_by=""):
    """Apply a signed change to one endpoint. The caller has already
    checked that a debit is covered; the CASE keeps the floor even if the
    balance moved since the read."""
    kind, ident = ep
    if kind in _COUNTY_KEY:
        c = econ_st["counties"][ident]
        k = _COUNTY_KEY[kind]
        c[k] = max(0, int(c.get(k) or 0) + int(delta))
        if kind == FOLK and int(delta) > 0:
            # the folk's INFLOW tally (v2.19 P3: the survey reads a 12-month ring of what the commons
            # take in; finance_engine rolls `folk_in_acc` into `folk_in_12m` at each month end)
            c["folk_in_acc"] = int(c.get("folk_in_acc") or 0) + int(delta)
    elif kind == CHAR:
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.gold = "
            "CASE WHEN coalesce(c.gold, 0) + $d < 0 THEN 0 "
            "ELSE coalesce(c.gold, 0) + $d END",
            {"id": ident, "d": int(delta)})
    elif kind == TITLE:
        conn.execute(
            "MATCH (t:TitleNode {id: $id}) SET t.gold = "
            "CASE WHEN coalesce(t.gold, 0) + $d < 0 THEN 0 "
            "ELSE coalesce(t.gold, 0) + $d END",
            {"id": ident, "d": int(delta)})
        line = {"label": ledger_label(why), "amount": int(delta)}
        if by:
            line["by"] = str(by)
        if countersigned_by:
            line["countersigned_by"] = str(countersigned_by)
        try:
            conn.execute(
                "CREATE (l:LedgerNode {id: $id, title_id: $t, day: $d, "
                "kind: $k, net: $n, lines: $l})",
                {"id": _ledger_id(conn, ident, day_ord, key), "t": ident,
                 "d": int(day_ord), "k": LEDGER_KIND, "n": int(delta),
                 "l": json.dumps([line])})
        except Exception:
            pass    # pre-finance worlds lack LedgerNode; the gold still landed
    elif kind == BOX:
        from db import strongbox
        b = strongbox.read_box(conn, ident)
        if b is None:
            return
        b["coin"] = max(0, int(b.get("coin") or 0) + int(delta))
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                     {"i": strongbox.box_id(ident), "b": json.dumps(b)})
    else:
        blob = _till_blob(conn, ident) or {}
        shop = blob.get("shop")
        if not isinstance(shop, dict):
            return
        shop["till"] = max(0, int(shop.get("till") or 0) + int(delta))
        blob["shop"] = shop
        from db import trade_engine as te
        te._save_blob(conn, ident, blob)


def _enclosing_econ():
    """The econ dict an enclosing finance pass already holds (daily_pass / _run_month / the
    sweep), found up the call stack as merchant_travel._active_econ finds it. A folk/church
    credit made inside the pass must land in THAT dict: a copy loaded and saved here would be
    overwritten by the pass's own save at its end (the credit lost, coin destroyed)."""
    import sys
    try:
        f = sys._getframe(2)
        for _ in range(40):
            if f is None:
                break
            if f.f_code.co_name in ("daily_pass", "_run_month", "weekly", "daily", "after_commit",
                                    "week_step", "daily_step"):
                loc = f.f_locals
                cand = loc.get("econ_st") if isinstance(loc.get("econ_st"), dict) else loc.get("econ")
                if isinstance(cand, dict) and "counties" in cand:
                    return cand
            f = f.f_back
    except Exception:
        pass
    return None


def transfer(conn, src, dst, pence, why, *, partial=False, key=None, day_ord=None,
             econ_st=None, by="", countersigned_by=""):
    """Move `pence` from src to dst. Returns the pence actually moved.

    src / dst: ("char", cid) | ("title", title_id) | ("till", structure_id) |
    None (the world: coin that leaves or enters). Both None moves nothing.

    A source that cannot cover `pence` moves nothing and returns 0 when
    partial is False; with partial=True it moves what it holds. A missing
    source, or a missing destination, moves nothing (no coin is ever burnt
    into a holder who is not there). `pence` <= 0 moves nothing.

    `why` labels the ledger line a title endpoint writes. `key` (optional)
    makes that ledger id caller-chosen and the transfer replay-safe — see the
    module docstring, which also warns about the till endpoint. `day_ord`
    (optional) dates that ledger line: a daily-pass caller replaying a past
    day must stamp THAT day, or the keyed id differs on replay and the coin
    lands twice (the fine's lesson, finances II).

    `by` / `countersigned_by` (optional, cases C2a) name who drew / moved the coin and which
    office witnessed it; they ride the title ledger line as `by` / `countersigned_by` so a
    case can cite WHO. Callers pass them only for the PLAYER's titles (or one under inquiry):
    an unnamed line is written exactly as before, so no NPC ledger grows.

    `econ_st` (optional) is the econ state dict the caller holds: a folk/church endpoint reads
    and writes it in place and the CALLER saves it. Omitted, a folk/church transfer loads the
    state the connection carries in `_sov_econ_live` (finance_works' in-flight state), else the
    saved econ state, changes it and saves it (a caller already holding its own copy must pass
    it, or its later save would erase this credit). A folk/church side with no such county
    exists nowhere: the transfer moves nothing.
    """
    src, dst = _endpoint(src), _endpoint(dst)
    pence = int(pence)
    if pence <= 0 or (src is None and dst is None):
        return 0

    own_econ = False
    if any(ep is not None and ep[0] in _COUNTY_KEY for ep in (src, dst)) and econ_st is None:
        # finance_works parks the econ state it is mid-way through on the connection
        # (`_sov_econ_live`); use that one - the owner saves it - before loading a second copy.
        live = getattr(conn, "__dict__", {}).get("_sov_econ_live")
        if not isinstance(live, dict):
            live = _enclosing_econ()
        if isinstance(live, dict):
            econ_st = live
        else:
            from db import econ
            econ_st = econ.load(conn)
            own_econ = True

    if dst is not None and dst[0] == BOX and not _read(conn, dst)[0]:
        from db import strongbox        # a box is made on the first deposit (scoped souls only)
        strongbox.ensure(conn, dst[1])
    have = None
    if src is not None:
        exists, have = _read(conn, src, econ_st)
        if not exists:
            return 0
    if dst is not None and not _read(conn, dst, econ_st)[0]:
        return 0

    stamp_day = None
    if (src is not None and src[0] == TITLE) or \
            (dst is not None and dst[0] == TITLE):
        stamp_day = int(day_ord) if day_ord is not None else _today_ord(conn)
        if key is not None:
            for ep in (src, dst):
                if ep is not None and ep[0] == TITLE and _ledger_exists(
                        conn, _ledger_id(conn, ep[1], stamp_day, key)):
                    return 0        # a replay: this account is already struck
    day_ord = stamp_day

    amount = pence
    if have is not None and have < pence:
        amount = have if partial else 0
    if amount <= 0:
        return 0

    if src is not None:
        _write(conn, src, -amount, why, day_ord, key, econ_st, by, countersigned_by)
    if dst is not None:
        _write(conn, dst, amount, why, day_ord, key, econ_st, by, countersigned_by)
    if own_econ:
        from db import econ
        econ.save(conn, econ_st)
    return amount


def pay(conn, payer_cid, pence, *, to=None, why, partial=False, key=None):
    """A character pays. `to` is an endpoint tuple or None (coin leaves the
    world, as a supper bought from nobody in particular). Returns the pence
    actually paid."""
    return transfer(conn, (CHAR, payer_cid), to, pence, why,
                    partial=partial, key=key)


def total_wealth(conn, cid):
    """A soul's purse plus his strongbox (0 for one with none): what a fine, a lender or a thief sees."""
    return balance(conn, (CHAR, cid)) + balance(conn, (BOX, cid))


def ensure_in_purse(conn, cid, pence):
    """Bring coin from his box into his purse until the purse holds `pence` (or the box is dry), for a
    caller that must pay from the purse. -> the purse's balance after."""
    have = balance(conn, (CHAR, cid))
    need = int(pence) - have
    if need > 0 and balance(conn, (BOX, cid)) > 0:
        transfer(conn, (BOX, cid), (CHAR, cid), need, "from his strongbox", partial=True)
        have = balance(conn, (CHAR, cid))
    return have


def draw_from_soul(conn, cid, pence, dst, why, *, partial=True, key=None, day_ord=None):
    """Pay `pence` out of a soul's wealth, purse first, then his strongbox, to `dst` (an endpoint or
    None). partial=False moves nothing unless the whole sum is there. -> pence moved."""
    pence = int(pence)
    if pence <= 0:
        return 0
    if not partial and total_wealth(conn, cid) < pence:
        return 0
    moved = transfer(conn, (CHAR, cid), dst, pence, why, partial=True, key=key, day_ord=day_ord)
    if moved < pence:
        moved += transfer(conn, (BOX, cid), dst, pence - moved, why, partial=True,
                          key=(f"{key}_box" if key else None), day_ord=day_ord)
    return moved
