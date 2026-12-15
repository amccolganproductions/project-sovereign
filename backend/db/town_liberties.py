"""town_liberties.py - A TOWN'S LIBERTIES, granted by charter (Living Towns, night run 2026-11-12;
plan section 11 "Liberties, works, growth - the long game", 7b "the town's liberties", 13b).

A small fixed set of freedoms a place may hold, each with a REAL mechanism somewhere else in the
game (this module owns the STORE, the dealing, the petition by rule, the price and the grant; the
mechanisms stay where they live):

  market    the right to a weekly market. schedule_model._is_market_day (the square fills on the
            place's own weekday: street_crowd, the stalls, the warden, the calendar, the Towns book)
            asks market_lacking(): a stamped place without the charter has NO market day. A village
            granted one gets its day (the weekday is the place's own, a hash of its id).
  fair      the right to a yearly fair. town_fair.fair_dates / fair_index ask held(): only a place
            with the charter has three days in summer, strangers on its green, performers.
  election  the free choice of the town's reeve. reeve_choosing: with it the town chooses at
            Michaelmas as it always did; WITHOUT it the lord names the head himself - the
            Michaelmas letter asks him to, and the sitting head stays until he does.
  farm      the farm of the render: the town pays a fixed sum a year (a twelfth each account day)
            instead of its weighted share of the month's render. render_ride.plan reads it from
            the place's blob, farm_due / resolve carry it; the lord's receipt for the county moves by
            (farm - the share the town would have paid), taken from or left with the county's folk
            before the render is gathered (finance_engine's one call), so coin is only ever moved by
            the existing drain, never made.

THE STORE (one store, no new column): the settlement's own blob (the LocationNode blob).
    blob["liberties"]         {key: {"day", "by": "custom"|"charter", "sum_d", "farm_d"}}   what it holds
    blob["liberties_refused"] {key: day}                                what the lord has refused it
A place whose blob has NO "liberties" is UNDEALT and keeps the old behaviour whole (market, election
and - for a Town or a City - the fair; no farm): so every world, and every place outside the lord's
seat county, plays as it always did. The day pass DEALS the seat county's places once, by their kind
and a stable hash of their ids (a City holds all three; a Town the market and the fair and, six
times in ten, the free election; a Village the market in four and the election in four of ten) -
the world's towns diverge. Nothing is ever taken from a place once dealt; the lord can only grant.

THE PETITION, BY RULE. Each day pass, a place of the seat county that holds the market and lacks
another liberty, whose notables are ABLE to pay (the offer is at most PURSE_SHARE of the purses of
its five richest) and whose people are PROSPEROUS (their mean purse reaches PROSPER_MEAN_D, a week's
wage for a house), may - by a keyed die, ASK_P a day - send its head to ask the lord for ONE liberty
it lacks and has not been refused within REFUSAL_REST_DAYS. It is the existing petition (kind
"liberty": petitions.open_petition, the letter, the docket, the council's answer_petition), with the
town's OFFER in its ask. Granted, the offer is gathered from the notables' own purses - pro rata to
what they can spare - into the lord's top title (purse.transfer, keyed: a replay pays nothing twice).
The farm's "offer" is the farm itself: a twelvemonth of the town's last share of the render at a
tenth over (FARM_PREMIUM). Refused, the town remembers: the petitioner's regard of the lord and a
few of its written souls' fall (the petition's own `_bump` path, extended by TOWN_REGARD_SOULS), and
the place is not asked again for that liberty for a year.

Nothing here speaks for anyone: the card, the ask and the answer's lines are fixed narration; the
petitioner's letter is the model's (bearer.petition_letter).
"""
import datetime
import json
import zlib

KEYS = ("market", "fair", "election", "farm")
NAMES = {"market": "the weekly market", "fair": "a yearly fair",
         "election": "the free choice of its reeve", "farm": "the farm of the render"}
BOOK = {"market": "Market charter", "fair": "Fair charter", "election": "Free election of its reeve",
        "farm": "Farm of the render"}
ASKS = {"market": "the charter of a weekly market", "fair": "the charter of a yearly fair",
        "election": "the right to choose its own reeve", "farm": "the farm of its render"}

# What a charter costs a town at the lord's chest (pence), by the place's kind (SCALE). The farm
# costs nothing beyond itself.
# The town's true reason for asking (a FACT line in the petitioner's letter, bearer.petition_letter):
# it lacks the liberty, and its folk have prospered (is_prosperous gates every petition).
# PROMPT TEXT - orchestrator owns wording
WHY = {"market": "{place} holds no market of its own, and its folk now have coin enough to want one",
       "fair": "{place} holds no fair, and its folk now have coin enough to want one",
       "election": "the lord names the {style} of {place} each Michaelmas; the town has prospered and "
                   "would choose its own",
       "farm": "{place} pays its share of the render month by month as it is gathered; the town would "
               "rather pay one fixed sum for the year"}

BASE_SUM_D = {"market": 1200, "fair": 1920, "election": 1440, "farm": 0}
KIND_SCALE = {"Village": 0.5, "Town": 1.0, "City": 1.5}

PROSPER_MEAN_D = 60            # the mean purse of the place's adult commoners (pence)
PROSPER_MIN_SOULS = 4          # fewer people than this are no town to speak for
POOL_SOULS = 5                 # the richest few who stand for the town's offer
PURSE_SHARE = 0.6              # ... and none gives more than this share of his purse
ABLE_MARGIN = 1.5              # the notables must hold this much over the offer to ask at all
ASK_P = 0.02                   # a day's chance that a place that can ask, asks
ASK_GAP_DAYS = 10              # at most one new liberty petition from the county in so many days
OPEN_MAX = 2                   # ... and never more than this many open at once
REFUSAL_REST_DAYS = 365        # a refused liberty is not asked again within a year
FARM_PREMIUM = 1.10            # the farm is a twelvemonth of the last share, a tenth over
FARM_MONTHS = 12
TOWN_REGARD_SOULS = 6          # written souls of the place who feel the lord's answer
TOWN_REGARD_GRANT = 5          # their opinion of him moves by this (the petitioner's own is the table's)
TOWN_REGARD_REFUSE = -4

_STATE_GAP = "liberty_ask_day"   # matters_state key: the last day a liberty petition was minted

_MEMO_MAX = 800
_PLACE = {}                      # sid -> {"type", "kind", "lib": dict | None, "refused": dict}
_LACKING_MARKET = set()          # sids of dealt places WITHOUT the market charter
_SYNCED = [None]                 # id(conn) the set was built for


def reset_memo():
    _PLACE.clear()
    _LACKING_MARKET.clear()
    _SYNCED[0] = None


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _h01(key):
    return (zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF) / 4294967296.0


def _blob(raw):
    try:
        v = json.loads(raw or "{}")
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def _kind_of(stype, name, blob):
    if stype == "Village":
        return "Village"
    from db import clergy_gen
    return clergy_gen._kind(name, blob)


# ---------------------------------------------------------------------------
# the store
# ---------------------------------------------------------------------------

def _read(conn, sid):
    """The memoised reading of a place: {"type", "kind", "lib", "refused"} or None for a node that
    is not a Settlement or a Village."""
    if sid in _PLACE:
        return _PLACE[sid]
    got = None
    rows = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.name, l.blob", {"id": sid})
    if rows and rows[0][0] in ("Settlement", "Village"):
        blob = _blob(rows[0][2])
        lib = blob.get("liberties")
        ref = blob.get("liberties_refused")
        got = {"type": rows[0][0], "kind": _kind_of(rows[0][0], rows[0][1] or "", blob),
               "lib": lib if isinstance(lib, dict) else None,
               "refused": ref if isinstance(ref, dict) else {}}
    if len(_PLACE) > _MEMO_MAX:
        _PLACE.clear()
    _PLACE[sid] = got
    return got


def _legacy(kind, key):
    """What an UNDEALT place holds: the game as it was before charters."""
    if key in ("market", "election"):
        return True
    if key == "fair":
        return kind in ("Town", "City")
    return False


def dealt(conn, sid):
    p = _read(conn, sid)
    return bool(p and p["lib"] is not None)


def held(conn, sid, key):
    """Does the place hold this liberty? (An unknown node holds none.)"""
    p = _read(conn, sid)
    if p is None:
        return False
    if p["lib"] is None:
        return _legacy(p["kind"], key)
    return isinstance(p["lib"].get(key), dict)


def entry(conn, sid, key):
    """The stored entry of a held liberty ({day, by, sum_d, farm_d}), or None. An undealt place's
    legacy liberties have no entry (they are held by old custom)."""
    p = _read(conn, sid)
    if p is None or p["lib"] is None:
        return None
    e = p["lib"].get(key)
    return dict(e) if isinstance(e, dict) else None


def held_keys(conn, sid):
    return [k for k in KEYS if held(conn, sid, k)]


def refused_day(conn, sid, key):
    p = _read(conn, sid)
    if p is None:
        return 0
    try:
        return int(p["refused"].get(key) or 0)
    except Exception:
        return 0


def kind_of(conn, sid):
    p = _read(conn, sid)
    return p["kind"] if p else ""


def market_lacking(sid):
    """schedule_model._is_market_day's one question: is this place a DEALT place without the
    market charter? A set lookup; empty until ensure_synced has read the world."""
    return sid in _LACKING_MARKET


def ensure_synced(conn):
    """Build the lacking-market set once per connection (the dealt places only: a blob that holds the
    word "liberties"). Cheap thereafter: one comparison."""
    if _SYNCED[0] == id(conn):
        return
    _SYNCED[0] = id(conn)
    _LACKING_MARKET.clear()
    _PLACE.clear()          # a new connection is a new world or save: no cached reading survives it
    # THE CHARTERS ARE DEALT BEFORE ANYONE READS THEM (review 2026-11-12): on Day 1 (or a save
    # loaded before the first midnight) an undealt place would read as holding market and election
    # "by old custom" in the Towns book, and lose half of them at the first midnight deal.
    try:
        deal_county(conn)
    except Exception as exc:
        print(f"[town_liberties] the county not dealt at load: {exc}")
    try:
        for sid, raw in _rows(
                conn, "MATCH (l:LocationNode) WHERE (l.type = 'Settlement' OR l.type = 'Village') "
                      "AND l.blob CONTAINS 'liberties' RETURN l.id, l.blob ORDER BY l.id"):
            lib = _blob(raw).get("liberties")
            if isinstance(lib, dict) and not isinstance(lib.get("market"), dict):
                _LACKING_MARKET.add(sid)
    except Exception as exc:
        print(f"[town_liberties] the charters unread: {exc}")


def deal_county(conn):
    """Deal every place of the lord's seat county its charters (idempotent: a dealt place is left
    be). Never inside a transaction. -> how many places were dealt now."""
    from db import matters, reeve_choosing
    pid = matters.player_id(conn)
    if not pid:
        return 0
    n = 0
    for sid, _name, _stype in reeve_choosing.places(conn, pid):
        try:
            if deal(conn, sid):
                n += 1
        except Exception as exc:
            print(f"[town_liberties] {sid} not dealt: {exc}")
    return n


def _write(conn, sid, mutate):
    """Re-read the blob fresh (nothing else clobbered), let `mutate(blob)` change it, write it back,
    forget the memo of the place. Never inside a transaction. -> the new blob or None."""
    rows = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob, l.type, l.name", {"id": sid})
    if not rows or rows[0][1] not in ("Settlement", "Village"):
        return None
    blob = _blob(rows[0][0])
    mutate(blob, _kind_of(rows[0][1], rows[0][2] or "", blob))
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": sid, "b": json.dumps(blob)})
    _PLACE.pop(sid, None)
    lib = blob.get("liberties")
    if isinstance(lib, dict) and not isinstance(lib.get("market"), dict):
        _LACKING_MARKET.add(sid)
    else:
        _LACKING_MARKET.discard(sid)
    _forget_town_day(sid)
    return blob


def _forget_town_day(sid):
    """What the town's day memos hold (fair days, market flags) is stale once a charter moves."""
    try:
        from db import town_fair
        town_fair.reset_memo()
    except Exception:
        pass


def dealt_for(sid, kind):
    """The liberties a place of this kind holds by old custom when it is dealt: a pure, stable
    function of the id."""
    out = ["market", "fair", "election"] if kind == "City" else []
    if kind == "Town":
        out = ["market", "fair"] + (["election"] if _h01(f"lib|election|{sid}") < 0.6 else [])
    elif kind == "Village":
        out = ([k for k, p in (("market", 0.45), ("election", 0.4))
                if _h01(f"lib|{k}|{sid}") < p])
    return out


def deal(conn, sid):
    """Stamp an undealt place with the liberties of its kind (by custom, day 0). Idempotent.
    -> True when it dealt now."""
    p = _read(conn, sid)
    if p is None or p["lib"] is not None:
        return False

    def mut(blob, kind):
        if isinstance(blob.get("liberties"), dict):
            return
        blob["liberties"] = {k: {"day": 0, "by": "custom", "sum_d": 0, "farm_d": 0}
                             for k in dealt_for(sid, kind)}
    return _write(conn, sid, mut) is not None


def grant(conn, sid, key, day, *, by="charter", sum_d=0, farm_d=0):
    """Record the charter on the place. An undealt place is first written out whole (what it held by
    old custom stays held). Idempotent on a liberty already held. -> True when written."""
    if key not in KEYS or _read(conn, sid) is None:
        return False
    if held(conn, sid, key):
        return False

    def mut(blob, kind):
        lib = blob.get("liberties")
        if not isinstance(lib, dict):
            lib = {k: {"day": 0, "by": "custom", "sum_d": 0, "farm_d": 0}
                   for k in KEYS if _legacy(kind, k)}
        lib[key] = {"day": int(day), "by": by, "sum_d": int(sum_d), "farm_d": int(farm_d)}
        blob["liberties"] = lib
        ref = blob.get("liberties_refused")
        if isinstance(ref, dict):
            ref.pop(key, None)
    return _write(conn, sid, mut) is not None


def note_refusal(conn, sid, key, day):
    def mut(blob, kind):
        ref = blob.get("liberties_refused")
        if not isinstance(ref, dict):
            ref = {}
        ref[key] = int(day)
        blob["liberties_refused"] = ref
    return _write(conn, sid, mut) is not None


def farm_year_d(conn, sid):
    """The place's farm, pence a year (0: it holds none)."""
    e = entry(conn, sid, "farm")
    return int(e.get("farm_d") or 0) if e else 0


def farm_month_of_blob(blob):
    """The place's farm for ONE account day, read straight off a blob the caller already holds
    (render_ride.plan has every place's): a twelfth of the year's farm. 0 for none."""
    lib = blob.get("liberties") if isinstance(blob, dict) else None
    e = lib.get("farm") if isinstance(lib, dict) else None
    if not isinstance(e, dict):
        return 0
    return max(0, int(round(int(e.get("farm_d") or 0) / float(FARM_MONTHS))))


# ---------------------------------------------------------------------------
# the people: who can pay, how prosperous the place is
# ---------------------------------------------------------------------------

def _purses(conn, sid):
    """[(gold, cid)] of the place's adult living commoners (anchored in the place, a structure of
    it or a room: reeve_choosing._souls_of), richest first, id order among equals."""
    from db import reeve_choosing
    ids = sorted(reeve_choosing._souls_of(conn, sid))
    if not ids:
        return []
    from db import matters, town_fair
    try:
        today = datetime.date.fromordinal(int(matters._today(conn)))
    except Exception:
        today = datetime.date(1066, 1, 1)
    out = []
    for cid, gold, dob, noble, roles in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                  "RETURN c.id, coalesce(c.gold, 0), c.dob, coalesce(c.is_noble, false), c.roles "
                  "ORDER BY c.id", {"ids": ids}):
        if noble or "Player" in [str(r) for r in (roles or [])]:
            continue
        if not town_fair._adult(dob, today):
            continue
        out.append((int(gold or 0), cid))
    out.sort(key=lambda t: (-t[0], t[1]))
    return out


def prosperity(conn, sid):
    """-> {"souls", "mean_d", "pool_d"}: how many commoners the place holds, their mean purse, and
    what its POOL_SOULS richest can spare (PURSE_SHARE of each purse)."""
    ps = _purses(conn, sid)
    n = len(ps)
    mean = (sum(g for g, _c in ps) / n) if n else 0.0
    pool = sum(int(g * PURSE_SHARE) for g, _c in ps[:POOL_SOULS])
    return {"souls": n, "mean_d": int(mean), "pool_d": int(pool)}


def is_prosperous(pr):
    return pr["souls"] >= PROSPER_MIN_SOULS and pr["mean_d"] >= PROSPER_MEAN_D


def offer_d(conn, sid, key):
    """What the town offers for the liberty (pence): the base by the place's kind. The farm costs
    no entry."""
    return int(round(BASE_SUM_D.get(key, 0) * KIND_SCALE.get(kind_of(conn, sid), 1.0)))


def last_share_d(conn, sid):
    """The place's share of the last render ride (what the farm is reckoned on), 0 if it has never
    ridden."""
    try:
        from db import finance_engine as fe
        t = ((fe._load_state(conn).get("render_rides") or {}).get("towns") or {}).get(sid)
        return int(t.get("share_d") or 0) if isinstance(t, dict) else 0
    except Exception:
        return 0


def farm_offer_d(conn, sid):
    """The yearly farm the town would offer: FARM_MONTHS of its last share at a tenth over; 0 when
    it has no known share."""
    s = last_share_d(conn, sid)
    return int(round(s * FARM_MONTHS * FARM_PREMIUM)) if s > 0 else 0


def terms(conn, sid, key, lord=None):
    """What granting this liberty would be, nothing touched: {ok, reason, sum_d, farm_d, top,
    place, pool}. ok False (with the reason as narration) for a place that is gone, one that holds
    it, a lord with no chest, an offer the notables can no longer cover, or a farm with nothing to
    reckon it on."""
    out = {"ok": False, "reason": "", "sum_d": 0, "farm_d": 0, "top": "", "place": "", "pool": []}
    p = _read(conn, sid)
    if p is None or key not in KEYS:
        out["reason"] = "There is no such town."
        return out
    rows = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": sid})
    out["place"] = (rows[0][0] if rows else "") or ""
    if held(conn, sid, key):
        out["reason"] = "The town holds that already."
        return out
    if key == "fair" and not held(conn, sid, "market"):
        out["reason"] = "A town without a market cannot hold a fair."
        return out
    if lord:
        from db import feasts
        top = feasts.house_of(conn, lord).get("top") or ""
        if not top:
            out["reason"] = "The lord holds no seal to charter under."
            return out
        out["top"] = top
    if key == "farm":
        out["farm_d"] = farm_offer_d(conn, sid)
        if out["farm_d"] <= 0:
            out["reason"] = "The town has no render to farm."
            return out
        out["ok"] = True
        return out
    s = offer_d(conn, sid, key)
    ps = _purses(conn, sid)[:POOL_SOULS]
    spare = [(int(g * PURSE_SHARE), cid) for g, cid in ps]
    if sum(a for a, _c in spare) < s:
        out["reason"] = "The town can no longer pay for it."
        return out
    out["sum_d"], out["pool"], out["ok"] = s, spare, True
    return out


def debt_offer(conn, pid, sid, loan_key="", state=None):
    """DEBT FOR A LIBERTY (P9): the live burgess loan the lord owes this town's Market Warden, that
    the town may settle in place of coin. -> {"key", "creditor", "creditor_name", "owed_d"} or None.
    It stands only while the loan exists with pence owing, is the lord's own, is a burgess loan, is
    not pressed into a court case, and its creditor is a living Market Warden of THIS town (the
    office; a loan that passed to the town's head stands no more). With `loan_key` only that loan
    is read (the re-check at answer time); without, the largest such loan (ties by key). Reads
    only."""
    from db import finance_engine as fe, finance_loans as fl
    st = fl._defaults(fe._load_state(conn) if state is None else state)
    wardens = set(fl.wardens_of_town(conn, sid))
    if not wardens:
        return None
    best = None
    for key in ([loan_key] if loan_key else sorted(st.get("loans") or {})):
        live = fl.loan_standing(conn, st, key, pid)
        if not live or live["pressed"] or live["rec"].get("kind") != "burgess":
            continue
        if live["rec"].get("creditor_cid") not in wardens:
            continue
        if best is None or live["owed_d"] > best["owed_d"]:
            best = {"key": key, "creditor": live["rec"]["creditor_cid"],
                    "creditor_name": live["rec"].get("creditor_name") or "", "owed_d": live["owed_d"]}
    return best


def _gather(conn, sid, key, t, day, debt=None):
    """Take the offer from the notables' purses, pro rata to what each can spare, into the lord's
    top title; the last pays the rounding. All or nothing: a gift refused midway is returned.
    `debt` = (creditor cid, pence): the FIRST `pence` of what is gathered goes into the creditor's
    purse instead of the lord's chest (the town buys the liberty with the lord's debt: the Warden is
    made whole, coin only moves purse to purse; the caller then forgives that much of the loan).
    -> pence moved (== sum_d) or 0."""
    from db import purse
    s = int(t["sum_d"])
    if s <= 0:
        return 0
    debt_cid, debt_left = (debt[0], int(debt[1])) if debt else ("", 0)
    debt_left = max(0, min(debt_left, s))
    spare = t["pool"]
    total = sum(a for a, _c in spare) or 1
    plan, left = [], s
    for i, (a, cid) in enumerate(spare):
        part = left if i == len(spare) - 1 else min(a, int(s * a / total))
        part = max(0, min(part, a))
        plan.append((cid, part))
        left -= part
    # the rounding that did not fit the last purse rides with the richest still able
    if left > 0:
        for i, (a, cid) in enumerate(spare):
            room = a - plan[i][1]
            add = min(room, left)
            plan[i] = (cid, plan[i][1] + add)
            left -= add
    if left > 0:
        return 0
    # F21: a title leg's ledger id is keyed (replay safety: the same day's key moves nothing the
    # second time). A rolled-back attempt leaves its keyed ledger lines (the credit and the
    # `|back`), so a same-day retry would meet its own old keys and move 0. The retry takes the
    # first free attempt suffix; a COMPLETED grant is guarded by the charter itself (terms: "the
    # town holds that already"), so no second gather can follow it.
    sfx = ""
    for n in range(0, 40):
        sfx = f"|r{n}" if n else ""
        if not any(purse._ledger_exists(conn, purse._ledger_id(conn, t["top"], int(day),
                                                                 f"liberty|{sid}|{key}|{cid}{sfx}"))
                   for cid, part in plan if part > 0):
            break
    done = []                              # (payer, endpoint it went to, pence, ledger key)

    def give_back():
        for pcid, dst, pmoved, pkey in done:    # nothing is half-paid
            purse.transfer(conn, dst, (purse.CHAR, pcid), pmoved,
                           f"The charter of {t['place'] or sid} not granted",
                           key=f"{pkey}|back", day_ord=int(day))

    for cid, part in plan:
        if part <= 0:
            continue
        to_debt = min(part, debt_left)
        debt_left -= to_debt
        for amt, dst, kk in ((to_debt, (purse.CHAR, debt_cid), f"liberty|{sid}|{key}|{cid}|debt"),
                             (part - to_debt, (purse.TITLE, t["top"]), f"liberty|{sid}|{key}|{cid}{sfx}")):
            if amt <= 0:
                continue
            moved = purse.transfer(conn, (purse.CHAR, cid), dst, amt,
                                   f"The charter of {t['place'] or sid}: {NAMES[key]}",
                                   key=kk, day_ord=int(day))
            if moved != amt:
                give_back()
                return 0
            done.append((cid, dst, moved, kk))
    return s


def grant_liberty(conn, sid, key, lord, day, *, farm_d=0, debt_key=""):
    """THE GRANT: gather the offer into the lord's chest and write the charter. -> {ok, reason,
    sum_d, farm_d, place, debt_d, debt_void, creditor_name}. The farm is held at the figure offered
    when the town asked (farm_d), if the lord's sitting at it was long; else at today's reckoning.

    `debt_key` (P9): the town offered to settle in the lord's debt. The loan is re-read NOW
    (debt_offer: it exists, owes, is unpressed, its creditor is still this town's Warden): the first
    min(price, owed) pence of the gather go into the creditor's purse and the loan is forgiven by
    exactly that (finance_loans.forgive); the remainder, if any, goes to the lord as ever. If the
    offer no longer stands, `debt_void` is set and the grant is the coin terms (or, if the town can
    not pay them, fails with a plain reason - the answer's own, never a silent charge)."""
    t = terms(conn, sid, key, lord)
    out = {"ok": False, "reason": "", "sum_d": 0, "farm_d": 0, "place": t["place"], "debt_d": 0,
           "debt_void": False, "creditor_name": ""}
    offer = None
    if debt_key and key != "farm":
        offer = debt_offer(conn, lord, sid, loan_key=debt_key)
        out["debt_void"] = offer is None
    if not t["ok"]:
        out["reason"] = t["reason"]
        if out["debt_void"] and t["reason"] == "The town can no longer pay for it.":
            out["reason"] = ("The debt the town meant to settle is no longer owed to its Warden, "
                             "and the town cannot pay the price in coin.")
        return out
    paid = 0
    if key != "farm":
        debt = None
        if offer:
            debt = (offer["creditor"], min(int(t["sum_d"]), int(offer["owed_d"])))
        paid = _gather(conn, sid, key, t, day, debt=debt)
        if paid != t["sum_d"]:
            out["reason"] = "The coin could not be counted out."
            return out
        if debt and debt[1] > 0:
            from db import finance_engine as fe, finance_loans as fl, purse
            res = fl.forgive(conn, fl._defaults(fe._load_state(conn)), offer["key"], debt[1],
                             why=f"the town of {t['place'] or 'the county'} bought its charter with it")
            forgiven = int(res.get("forgiven") or 0) if res.get("ok") else 0
            forgiven = max(0, min(forgiven, debt[1]))
            if forgiven > 0:
                out["debt_d"], out["creditor_name"] = forgiven, offer["creditor_name"]
            # F12: only the UNFORGIVEN remainder moves on. The loan may have shrunk between the
            # offer and now (forgive cuts min(asked, owed)); the Warden keeps exactly what the
            # debt let go, and the rest of what the town paid him goes to the lord's chest as the
            # coin terms - coin conserved on every branch.
            rest = debt[1] - forgiven
            if rest > 0:
                back = purse.transfer(conn, (purse.CHAR, offer["creditor"]), (purse.TITLE, t["top"]), rest,
                                      f"The charter of {t['place'] or sid}: the debt was not settled",
                                      key=f"liberty|{sid}|{key}|debt_returned", day_ord=int(day))
                if back != rest:
                    print(f"[town_liberties] the Warden could not return {rest - back}d of the "
                          f"charter of {sid} (his purse was spent)")
            if forgiven == 0:
                out["debt_void"] = True
    fd = int(farm_d) if (key == "farm" and int(farm_d) > 0) else int(t["farm_d"])
    if not grant(conn, sid, key, day, by="charter", sum_d=paid, farm_d=fd if key == "farm" else 0):
        out.update(reason="The charter could not be written.", sum_d=paid)
        return out
    out.update(ok=True, sum_d=paid, farm_d=fd if key == "farm" else 0)
    return out


def regard(conn, sid, delta, head=""):
    """The place's written souls feel the lord's answer: their opinion of him moves by `delta`
    (the petition's own `_bump` path, drama_engine._bump_edge). The petitioner has his own move from
    the petition table and is skipped here. -> how many moved."""
    n = 0
    try:
        from db import drama_engine as de, matters, reeve_choosing
        pid = matters.player_id(conn)
        if not pid or not delta:
            return 0
        for cid in reeve_choosing.written_souls(conn, sid)[:TOWN_REGARD_SOULS]:
            if cid == head or cid == pid:
                continue
            de._bump_edge(conn, cid, pid, "OPINION_OF", int(delta))
            n += 1
    except Exception as exc:
        print(f"[town_liberties] the town's regard not moved ({sid}): {exc}")
    return n


# ---------------------------------------------------------------------------
# the petition's words and its validity
# ---------------------------------------------------------------------------

def ask_text(conn, sid, key, place, sum_d=0, farm_d=0, debt_d=0, creditor_name="", owed_d=0):
    """The petition's `matter` (fixed narration; also the facts the petitioner's letter carries).
    With `debt_d` (P9) the price is the lord's DEBT: the town offers to settle `debt_d` of the
    `owed_d` he owes `creditor_name`, its Market Warden, and pays the rest of the price (if any)
    to the lord in coin."""
    from db import finance_model as fm
    if key == "farm":
        return (f"{ASKS[key]} of {place}: a yearly farm of {fm.fmt_lsd(int(farm_d))} in place of the "
                f"monthly render")
    if int(debt_d) > 0:
        rest = int(sum_d) - int(debt_d)
        tail = (f", and the remaining {fm.fmt_lsd(rest)} to you in coin" if rest > 0 else "")
        return (f"{ASKS[key]} for {place}, for which the town offers {fm.fmt_lsd(int(sum_d))}: "
                f"it would pay {creditor_name}, its Market Warden, {fm.fmt_lsd(int(debt_d))} of the "
                f"{fm.fmt_lsd(int(owed_d))} you owe him, and so settle that much of your debt{tail}")
    return (f"{ASKS[key]} for {place}, for which the town offers {fm.fmt_lsd(int(sum_d))}")


_VOID_TERMS = {}                 # (petition id, today) -> can the town still pay the coin price


def _refresh_debt_offer(conn, pid, p, persist=False):
    """The stored petition's debt offer against the live loan. -> the live `debt_offer` (or None
    when the petition carries none / it no longer stands). When the facts moved (the lord repaid
    part, or the loan is gone) the fields and `matter` of the petition dict `p` the caller holds
    are rewritten IN MEMORY, so the docket line says what is true now on that very build; the
    coin terms stand when the debt does not. READ PATHS NEVER WRITE (matters.build(write=False)
    promises it): the store is rewritten only with `persist=True` - the daily pass - in ONE save
    that also bumps the docket's epoch, so a stale card is never served for the hour."""
    lk = str(p.get("forgive_loan_key") or "")
    if not lk:
        return None
    sid, key = str(p.get("sid") or ""), str(p.get("liberty") or "")
    live = debt_offer(conn, pid, sid, loan_key=lk)
    sum_d = int(p.get("sum_d") or 0)
    now_d = min(sum_d, int(live["owed_d"])) if live else 0
    if now_d == int(p.get("forgive_d") or 0) and (not live or int(live["owed_d"]) == int(p.get("debt_owed_d") or 0)):
        return live
    try:
        place = p.get("place") or "the town"
        fields = {"forgive_d": now_d, "debt_owed_d": int(live["owed_d"]) if live else 0,
                  "coin_d": sum_d - now_d, "forgive_loan_key": lk if live else "",
                  "matter": ask_text(conn, sid, key, place, sum_d, 0, now_d,
                                     (live or {}).get("creditor_name", ""),
                                     (live or {}).get("owed_d", 0))}
        if not live:
            fields["debt_void"] = ("The Warden no longer holds your debt; the town offers its price "
                                   "in coin.")
            fields["matter"] += " (the debt it meant to settle is no longer owed to its Warden)"
        fields["ask"] = fields["matter"]       # the docket line reads `ask` (PETITION_KINDS "ask": "{matter}")
        p.update(fields)
        if persist:
            from db import matters
            ms = matters.load_matters_state(conn)
            hit = False
            for sp in ms.get("petitions") or []:
                if sp.get("id") == p.get("id"):
                    sp.update(fields)
                    hit = True
            if hit:
                matters.save_matters_state(conn, ms)
                matters.bump_epoch()
    except Exception as exc:
        print(f"[town_liberties] petition {p.get('id')} not refreshed: {exc}")
    return live


def _refresh_open_offers(conn, pid):
    """The WRITE path of the debt-offer refresh: the day pass strikes what moved into the store."""
    for p in open_liberty_petitions(conn):
        if p.get("forgive_loan_key"):
            _refresh_debt_offer(conn, pid, p, persist=True)


def _can_still_pay(conn, p, sid, key, pid):
    """`terms(...)['ok']` for a petition whose debt offer is void, scanned at most once a day per
    petition (the docket asks on every build; the purses are counted when he answers)."""
    from db import econ
    memo_key = (p.get("id"), int(econ.world_date(conn)[0]))
    if memo_key not in _VOID_TERMS:
        if len(_VOID_TERMS) > 256:
            _VOID_TERMS.clear()
        _VOID_TERMS[memo_key] = bool(terms(conn, sid, key, pid)["ok"])
    return _VOID_TERMS[memo_key]


def petition_valid(conn, pid, p):
    """petitions.still_valid's question for a liberty petition: the town still lacks it (and, for a
    fair, still has its market). -> (ok, why_not). A petition that offers to settle in the lord's
    debt re-reads the live loan: gone or repaid or pressed or no longer the town's Warden's, the
    offer is void (the docket line says so) and the petition stands on its coin terms if the town
    can still pay them, else lapses with a plain reason. Reads only."""
    sid, key = str(p.get("sid") or ""), str(p.get("liberty") or "")
    # CHEAP (the docket asks this on every build): the purses are counted when the lord answers
    # (grant_liberty -> terms), where a town that can no longer pay fails with its reason. The
    # one exception is a void debt offer, which needs the coin terms to be sure it can stand.
    if key not in KEYS or _read(conn, sid) is None:
        return False, "There is no such town."
    if held(conn, sid, key):
        return False, "The town holds that already."
    if key == "fair" and not held(conn, sid, "market"):
        return False, "A town without a market cannot hold a fair."
    if p.get("forgive_loan_key") or p.get("debt_void"):
        if _refresh_debt_offer(conn, pid, p) is None and not _can_still_pay(conn, p, sid, key, pid):
            return False, ("The debt the town meant to settle is no longer owed to its Warden, "
                           "and the town cannot pay the price in coin.")
    return True, ""


def open_liberty_petitions(conn):
    from db import petitions
    return [p for p in petitions.open_petitions(conn) if p.get("kind") == "liberty"]


def answer_petition(conn, pid, p, granted, today):
    """The lord's word on a liberty petition (petitions.answer, after the petition left the store).
    -> {"ok", "reason", "line"}. Grant: the charter; refusal: the town remembers."""
    sid, key = str(p.get("sid") or ""), str(p.get("liberty") or "")
    head = p.get("cid") or ""
    if granted:
        r = grant_liberty(conn, sid, key, pid, today, farm_d=int(p.get("farm_d") or 0),
                          debt_key=str(p.get("forgive_loan_key") or ""))
        if not r["ok"]:
            return {"ok": False, "reason": r["reason"], "line": ""}
        regard(conn, sid, TOWN_REGARD_GRANT, head)
        try:
            from db import matters
            matters.bump_epoch()
        except Exception:
            pass
        place = r["place"] or "the town"
        if key == "farm":
            return {"ok": True, "reason": "", "line": f"You grant {place} the farm of its render."}
        from db import finance_model as fm
        line = f"You grant {place} {NAMES[key]}."
        if r["debt_d"] > 0:
            line += (f" The town pays {r['creditor_name']} {fm.fmt_lsd(r['debt_d'])}, and your debt "
                     f"to him falls by that much")
            line += (f"; the remaining {fm.fmt_lsd(r['sum_d'] - r['debt_d'])} is paid to you in coin."
                     if r["sum_d"] > r["debt_d"] else ".")
        elif r["debt_void"] or p.get("debt_void"):   # (the docket refresh already voided the stored offer)
            line += (f" The debt it meant to settle is no longer owed to its Warden, so the town pays "
                     f"{fm.fmt_lsd(r['sum_d'])} in coin.")
        return {"ok": True, "reason": "", "line": line}
    note_refusal(conn, sid, key, today)
    regard(conn, sid, TOWN_REGARD_REFUSE, head)
    place = p.get("place") or "the town"
    return {"ok": True, "reason": "", "line": f"You refuse {place} {NAMES[key]}."}


# ---------------------------------------------------------------------------
# the day pass: the dealing, and the petition by rule
# ---------------------------------------------------------------------------

def _wanted(conn, sid, today):
    """The one liberty a dealt place lacking some would ask for now, or ''. The order is the
    town's want: the market first (a village without one), then the choice of its reeve, then the
    fair, then the farm (which asks the others to have been settled: a town with no market is no
    farmer)."""
    for key in ("market", "election", "fair", "farm"):
        if held(conn, sid, key):
            continue
        rd = refused_day(conn, sid, key)
        if rd and int(today) - rd < REFUSAL_REST_DAYS:
            continue
        if key == "fair" and not held(conn, sid, "market"):
            continue
        if key == "farm" and not (held(conn, sid, "market") and held(conn, sid, "election")):
            continue
        return key
    return ""


def ask_by_rule(conn, pid, sid, name, today, head):
    """One place's yearly-ish roll. -> the petition record or None. The die is keyed on (place,
    day): a replayed day asks nothing twice."""
    from db import petitions
    if _h01(f"libask|{sid}|{today}") >= ASK_P:
        return None
    key = _wanted(conn, sid, today)
    if not key:
        return None
    pr = prosperity(conn, sid)
    if not is_prosperous(pr):
        return None
    t = terms(conn, sid, key, pid)
    if not t["ok"]:
        return None
    if key != "farm" and pr["pool_d"] < t["sum_d"] * ABLE_MARGIN:
        return None
    place = name or t["place"] or "the town"
    offer = debt_offer(conn, pid, sid) if (key != "farm" and t["sum_d"] > 0) else None
    debt_d = min(int(t["sum_d"]), int(offer["owed_d"])) if offer else 0
    matter = ask_text(conn, sid, key, place, t["sum_d"], t["farm_d"], debt_d,
                      (offer or {}).get("creditor_name", ""), (offer or {}).get("owed_d", 0))
    try:
        from db import reeves
        style = reeves.style_of(conn, sid).lower()
        role = f"{style} of {place}"
    except Exception:
        style, role = "reeve", ""
    why = WHY[key].format(place=place, style=style or "reeve")
    extra = {"sid": sid, "liberty": key, "sum_d": int(t["sum_d"]), "farm_d": int(t["farm_d"]),
             "place": place, "reason": why}
    if offer:
        # the price is the lord's DEBT (P9): data fields the docket / letter / a spoken line read
        extra.update(forgive_loan_key=offer["key"], forgive_d=debt_d, coin_d=int(t["sum_d"]) - debt_d,
                     debt_owed_d=int(offer["owed_d"]), debt_creditor=offer["creditor"],
                     debt_creditor_name=offer["creditor_name"])
    return petitions.open_petition(
        conn, "liberty", head, today, pid=pid, target_cid=pid, matter=matter, role=role,
        extra=extra)


def daily_pass(conn, day_ord, events=None):
    """On the day tick (beside reeve_choosing.daily_pass). Deals the seat county's places once; then
    rolls the petitions by rule. Idempotent per day. -> how many petitions minted."""
    from db import matters, reeve_choosing, render_ride
    pid = matters.player_id(conn)
    if not pid:
        return 0
    ensure_synced(conn)
    county = render_ride.seat_county(conn, pid)
    if not county:
        return 0
    day_ord = int(day_ord)
    try:
        from db import needs as _needs
        if _needs.SPAN_SUSPEND:
            return 0                    # nobody asks inside the Turning, the lord is not there
    except Exception:
        pass
    try:
        _refresh_open_offers(conn, pid)     # F8/F19: the write path of the debt-offer refresh
    except Exception as exc:
        print(f"[town_liberties] offers not refreshed: {exc}")
    places = reeve_choosing.places(conn, pid)
    deal_county(conn)
    ms = matters.load_matters_state(conn)
    last = int(ms.get(_STATE_GAP) or 0)
    if day_ord - last < ASK_GAP_DAYS:
        return 0
    if len(open_liberty_petitions(conn)) >= OPEN_MAX:
        return 0
    open_places = {str(p.get("sid") or "") for p in open_liberty_petitions(conn)}
    minted = 0
    for sid, name, _stype in places:
        if sid in open_places:
            continue
        try:
            head = _head_of(conn, sid)
            if not head:
                continue
            if ask_by_rule(conn, pid, sid, name, day_ord, head):
                minted += 1
                ms = matters.load_matters_state(conn)
                ms[_STATE_GAP] = day_ord
                matters.save_matters_state(conn, ms)
                break                   # one a pass; the gap keeps the county from queueing a flood
        except Exception as exc:
            print(f"[town_liberties] {sid} asks nothing: {exc}")
    return minted


def _head_of(conn, sid):
    """The place's living, free head (the HEADS edge), or ''."""
    from db import reeve_choosing
    for cid, _since, _kind, alive in reeve_choosing._head_rows(conn, sid):
        if alive and reeve_choosing._free(conn, cid):
            return cid
    return ""


# ---------------------------------------------------------------------------
# the Towns book's lines
# ---------------------------------------------------------------------------

def _date_s(day_ord):
    try:
        from db import finance_model as fm
        d = datetime.date.fromordinal(int(day_ord))
        return f"{d.day} {fm.MONTH_NAMES[d.month - 1]} {d.year}"
    except Exception:
        return ""


def book_lines(conn, sid, today_ord, year):
    """[{key, label, held, note}] for the Towns book: every liberty, whether the place holds it and
    one fixed line of how (old custom, charter and its price) or why not (refused on a date, or
    asked and awaiting the lord). READS ONLY."""
    from db import finance_model as fm
    open_keys = {str(p.get("liberty") or "") for p in open_liberty_petitions(conn)
                 if str(p.get("sid") or "") == sid}
    out = []
    for key in KEYS:
        h = held(conn, sid, key)
        note = ""
        if h:
            e = entry(conn, sid, key)
            if e is None or e.get("by") == "custom":
                note = "by old custom"
            else:
                note = f"granted {_date_s(e.get('day'))}"
                if key == "farm":
                    note += f": {fm.fmt_lsd(int(e.get('farm_d') or 0))} a year"
                elif int(e.get("sum_d") or 0) > 0:
                    note += f", for {fm.fmt_lsd(int(e['sum_d']))}"
            if key == "fair":
                try:
                    from db import town_fair
                    ds = town_fair.fair_dates(conn, sid, int(year))
                    if ds:
                        a, b = ds[0], ds[-1]
                        note += (f"; held {a.day}-{b.day} {fm.MONTH_NAMES[a.month - 1]}"
                                 if a.month == b.month else
                                 f"; held {a.day} {fm.MONTH_NAMES[a.month - 1]} to "
                                 f"{b.day} {fm.MONTH_NAMES[b.month - 1]}")
                except Exception:
                    pass
        elif key in open_keys:
            note = "asked of you, awaiting your word"
        else:
            rd = refused_day(conn, sid, key)
            note = f"refused {_date_s(rd)}" if rd else ""
        out.append({"key": key, "label": BOOK[key], "held": bool(h), "note": note})
    return out


# ---------------------------------------------------------------------------
# P10: THE BURGESSES' MONEY - the town's share of a wall, gathered from its people; what they
# cannot find is borrowed BY THE TOWN from a named moneylender and repaid month by month
# ---------------------------------------------------------------------------
DEBT_PREMIUM = 1.10            # the moneylender wants a tenth over
DEBT_MONTHS = 12               # ... back in this many monthly instalments
_GATHER_KEEP = 24              # idempotence records kept on the blob


def _take(conn, plan, dst, why, key, day, done=None):
    """Move each (cid, pence) of `plan` from his purse to `dst` (purse door, keyed). -> moved. `done`
    (a list) collects (cid, pence moved) so a refused gathering can give each his own back."""
    from db import purse
    moved = 0
    for cid, part in plan:
        if part > 0:
            got = purse.transfer(conn, (purse.CHAR, cid), dst, part, why,
                                 key=f"{key}|{cid}", day_ord=int(day))
            moved += got
            if done is not None and got > 0:
                done.append((cid, got))
    return moved


def _folk_exists(conn, county_id):
    """Does the county's folk purse exist in the econ state a transfer would use (the in-flight one the
    connection or an enclosing pass holds, else the saved one)? Checked before any coin moves."""
    from db import econ, purse
    st = getattr(conn, "__dict__", {}).get("_sov_econ_live")
    if not isinstance(st, dict):
        st = purse._enclosing_econ()
    if not isinstance(st, dict):
        st = econ.load(conn)
    return isinstance(((st or {}).get("counties") or {}).get(county_id), dict)


def _plan(conn, sid, want, exclude=()):
    """What the town's pool (the liberty rule: the richest POOL_SOULS, PURSE_SHARE of each) can give
    toward `want` pence, pro rata to what each can spare: [(cid, pence)], nothing touched. `exclude`:
    souls never asked (the creditor is not asked to pay himself)."""
    skip = set(exclude or ())
    spare = [(int(g * PURSE_SHARE), cid) for g, cid in _purses(conn, sid)
             if cid not in skip][:POOL_SOULS]
    total = sum(a for a, _c in spare)
    want = max(0, min(int(want), total))
    if want <= 0:
        return []
    out, left = [], want
    for i, (a, cid) in enumerate(spare):
        part = left if i == len(spare) - 1 else min(a, int(want * a / total))
        part = max(0, min(part, a, left))
        out.append((cid, part))
        left -= part
    for i, (a, cid) in enumerate(spare):          # the rounding rides with the richest still able
        add = min(a - out[i][1], left)
        out[i] = (cid, out[i][1] + add)
        left -= add
    return out


def gather_for_wall(conn, sid, share_d, county_id, day, holder_cid, order=""):
    """The town's share of a wall (pence): gathered from its commoners into the county's folk purse
    (the masons' wages); a shortfall is BORROWED BY THE TOWN from a named moneylender (his coin to the
    same purse) and written to blob['town_debt']. No lender able to pay -> nothing moves.
    -> {ok, gathered_d, borrowed_d, creditor_cid, reason?}; the same call again moves nothing. `order`
    names the order (finance_works counts them per county): a second order on the same day, after the
    first was abandoned, is a new gathering and not a replay of the first."""
    from db import finance_loans, purse
    out = {"ok": False, "gathered_d": 0, "borrowed_d": 0, "creditor_cid": ""}
    share_d = int(share_d)
    rows = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": sid})
    if share_d <= 0 or not rows:
        out["reason"] = "nothing_to_gather" if rows else "no_town"
        return out
    ikey = f"wallgather|{sid}|{int(day)}|{share_d}|{holder_cid}" + (f"|{order}" if order else "")
    for g in _blob(rows[0][0]).get("town_gathers") or []:
        if isinstance(g, dict) and g.get("key") == ikey:
            return dict(g["out"], ok=True)
    dst = (purse.FOLK, county_id)
    if not _folk_exists(conn, county_id):
        out["reason"] = "no_folk_purse"             # nowhere for the coin to go: nothing moves
        return out
    # THE PEOPLE FIRST (night review P10): the burgesses give what they can spare, then a lender who is
    # NONE of them (his own purse is never both gathered and lent) lends only the true shortfall
    plan = _plan(conn, sid, share_d)
    townsfolk = {c for c, _p in plan}
    need = share_d - sum(p for _c, p in plan)
    lenders = []
    if need > 0:                                    # asked BEFORE a penny moves: no lender, no gathering
        lenders = [m for m in finance_loans.moneylenders(conn, need=need, near=county_id,
                                                         exclude=tuple(sorted({holder_cid} | townsfolk)))
                   if m["cid"] not in townsfolk and m["cid"] != holder_cid]
        if not lenders:
            out["reason"] = "no_lender"
            return out
    done = []
    gathered = _take(conn, plan, dst, "The burgesses' share of the wall", ikey, day, done)
    need = share_d - int(gathered)                  # the TRUE shortfall, after what really came in
    lender = None
    if need > 0:
        for m in lenders or finance_loans.moneylenders(conn, need=need, near=county_id,
                                                       exclude=tuple(sorted({holder_cid} | townsfolk))):
            if m["cid"] in townsfolk or m["cid"] == holder_cid:
                continue
            if purse.transfer(conn, (purse.CHAR, m["cid"]), dst, need,
                              f"A loan to the town of {sid} for its wall", key=f"{ikey}|loan",
                              day_ord=int(day)) == need:
                lender = m
                break
        if lender is None:
            # no lender (or the purses moved under us): every penny gathered goes back, nothing owed
            for cid, got in done:
                back = purse.transfer(conn, dst, (purse.CHAR, cid), got, "The wall's gathering given back",
                                      key=f"{ikey}|refund|{cid}", day_ord=int(day))
                if back != got:
                    print(f"[town_liberties] {sid}: refund to {cid} short ({back} of {got})")
            out["reason"] = "no_lender"
            return out
    out.update(ok=True, gathered_d=int(gathered))
    if lender:
        out.update(borrowed_d=int(need), creditor_cid=lender["cid"])

    def note(blob, _kind):
        if lender:
            blob.setdefault("town_debt", []).append(
                {"creditor_cid": lender["cid"], "creditor_name": lender["name"], "principal_d": int(need),
                 "owed_d": int(round(need * DEBT_PREMIUM)), "day": int(day), "for": "wall"})
        gs = blob.setdefault("town_gathers", [])
        gs.append({"key": ikey, "out": dict(out)})
        del gs[:-_GATHER_KEEP]
    _write(conn, sid, note)
    return out


def repay_town_debt(conn, sid, day):
    """Monthly (idempotent per month): the town's people pay the OLDEST debt an instalment (a twelfth of
    what was owed at the start, what the pool can spare, never more than is owed) into the creditor's
    purse; a paid debt is removed. ONE instalment a month for the whole town (blob['town_debt_month']):
    paying one debt off never lets the next take a second instalment the same month, and a month that
    moves nothing still counts (the debt waits). The creditor is never asked to pay himself; a dead
    creditor's debt passes to his heir (finance_loans._heir_of, as a dead creditor's loan does), or is
    forgiven when he leaves none. -> pence paid."""
    from db import finance_loans, purse
    rows = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": sid})
    blob0 = _blob(rows[0][0]) if rows else {}
    debts = blob0.get("town_debt")
    if not isinstance(debts, list) or not debts or not isinstance(debts[0], dict):
        return 0
    d0, month = debts[0], int(day) // 30
    last = d0.get("paid_month")
    if blob0.get("town_debt_month") is not None:
        last = max(int(blob0["town_debt_month"]), int(last) if last is not None else -1)
    if last is not None and int(last) >= month:
        return 0
    cred = str(d0.get("creditor_cid") or "")
    live = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), c.name", {"c": cred})
    heir, heir_name, forgiven = None, "", False
    if not live or live[0][0]:
        heir = finance_loans._heir_of(conn, cred) if live else None
        if heir:
            r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": heir})
            heir_name, cred = (str(r[0][0] or "") if r else ""), heir
        else:
            forgiven = True
    paid = 0
    if not forgiven:
        inst = max(1, -(-int(round(int(d0.get("principal_d") or 0) * DEBT_PREMIUM)) // DEBT_MONTHS))
        plan = _plan(conn, sid, min(inst, int(d0.get("owed_d") or 0)), exclude=(cred,))
        paid = _take(conn, plan, (purse.CHAR, cred), "The town repays its loan",
                     f"debtrepay|{sid}|{month}", day)

    def pay(blob, _kind):
        blob["town_debt_month"] = month
        ds = blob.get("town_debt") or []
        if ds and forgiven:
            ds.pop(0)                               # the creditor is dead and no one claims it
        elif ds:
            if heir:
                ds[0]["creditor_cid"], ds[0]["creditor_name"] = heir, heir_name or heir
            ds[0]["owed_d"] = max(0, int(ds[0].get("owed_d") or 0) - int(paid))
            ds[0]["paid_month"] = month
            if ds[0]["owed_d"] <= 0:
                ds.pop(0)
        if "town_debt" in blob and not ds:
            blob.pop("town_debt", None)
    _write(conn, sid, pay)
    return int(paid)
