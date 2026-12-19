"""
blackmail.py - Epic C phase C7: BLACKMAIL BOTH WAYS, ON DEEDS (the one-store engine).

ONE STORE. The leverage is KNOWS_DEED itself: a secret deed a soul KNOWS that its
doers would not have known he knew. Nothing here copies a secret anywhere. The
only state this module keeps is the LEDGER of what was asked and answered:

  GameState.blackmail_state (JSON, '' when untouched)
    cursor_day  last daily_pass day
    holds       "knower|target|deed_id" -> {knower, target, deed_id, since_min,
                last_demand_day, complied_count, refused_count}
    demands     bm_id -> DemandRecord (see open_demand)
    votes       "voter|title_id|motion_key" -> a council vote a soul is BOUND to
    silences    "silenced|silence_deed_id" -> a silence the soul swore
    favours     "debtor|creditor" -> a favour owed, redeemable (redeem_favour)

THE LAWS THIS FILE KEEPS (c7_common.md, the rulings):
  * No referees: a demand is answered by the target's OWN act (comply/refuse) in
    its turn; off-screen by the keyed rule (npc_decide_demand / npc_decide_response).
  * Natural mechanisms, no caps: paying never erases KNOWS_DEED and sets no
    one-shot flag. Repeat demands are governed by the purse, the bitterness the
    last payment bred (OPINION/TRUST/stress/IS_RIVAL), REPEAT_WEARINESS and the
    blackmailer's own rest curve.
  * Speed of word: a remote demand and its answer ride as letters; neither the
    coin nor the exposure lands before the letter does.
  * A demand OVERHEARD, or a letter FOUND by a third party, is itself a deed
    ("extorted", crime "extortion"): record_extorted().
  * Coin moves only through purse.transfer. Letters are always signed. No spoken
    line is written here (the model writes them in Parts 2-3); narrate_* are
    third-person instrument terms.
  * Catch-up equivalence: daily_pass derives its clock from day_ord and every roll
    is keyed (zlib.crc32), never random.
"""
from __future__ import annotations

import json
import os
import zlib

RESPONSE_DUE_DAYS = 14          # an open demand's window before silence counts as refusal
APPROACH_STALE_MIN = 120        # a walk-up that never reached the target resets, no refusal
REPLY_GRACE_DAYS = 21           # a reply riding back may take this long past the due day
HISTORY_KEEP_DAYS = 180         # resolved demands older than this are pruned (bookkeeping, not a cap)
MAX_KEEP_ASKS_PER_DAY = 2
CATCHUP_MAX_DAYS = 30           # daily_pass replays at most this many missed days (older ones are skipped, as off_screen's)
MAX_WORLD_DEMANDS_PER_DAY = 4
WORD_EXPOSE_SEEDS = 3
MAX_AMOUNT = 500
ASK_COOLDOWN_DAYS = 7           # an NPC who held (or was answered) does not re-ask inside a week
UNRESOLVED = ("approaching", "in_flight", "open", "reply_in_flight")
TERMINAL = ("complied", "refused", "lapsed")
DEMAND_KINDS = ("coin", "silence", "vote", "favour", "tell")   # tell: cases C6a
_COLUMN = "blackmail_state"
_PLOT_KINDS = ("plot_begun", "conspired", "pledged")
_HIGH_KINDS = _PLOT_KINDS + ("murder", "poison", "bite", "secret_faith")
_HIGH_CRIMES = ("murder", "treason", "poisoning", "heresy", "kinslaying")
_MID_KINDS = ("embezzlement", "assault", "housebreak", "extorted")

WAR_FAVOUR_DAYS = 180
STATE_DEFAULT = {"cursor_day": 0, "holds": {}, "demands": {}, "votes": {},
                 "silences": {}, "favours": {}, "war_favours": {}}


# --------------------------------------------------------------------- plumbing

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _guard(label, fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception as exc:
        print(f"[blackmail] {label} skipped: {exc}")
        return None


def _player(conn):
    from db import word
    return word.player_id(conn)


def _now(conn):
    from db import post_engine
    return int(post_engine._now_abs(conn))


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(row) and not bool(row[0])


def _name(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row and row[0] else "someone")


def _traits(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits", {"c": cid})
    return (set(row[0] or ()) | set(row[1] or ())) if row else set()


def _score(conn, table, a, b):
    row = _one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) RETURN r.score",
               {"a": a, "b": b})
    return int(row[0] or 0) if row else 0


def _bump(conn, table, a, b, delta):
    from db import diplomacy
    diplomacy._bump_rel(conn, table, a, b, int(delta))


def _set_fear_floor(conn, a, b, floor):
    """FEAR_OF(a -> b).score = max(current, floor), creating the edge when absent."""
    row = _one(conn, "MATCH (x:Character {id: $a})-[r:FEAR_OF]->(y:Character {id: $b}) RETURN r.score",
               {"a": a, "b": b})
    if row is not None:
        if int(row[0] or 0) < floor:
            conn.execute("MATCH (x:Character {id: $a})-[r:FEAR_OF]->(y:Character {id: $b}) SET r.score = $s",
                         {"a": a, "b": b, "s": int(floor)})
    else:
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:FEAR_OF {score: $s}]->(y)",
                     {"a": a, "b": b, "s": int(floor)})


def _make_rival(conn, a, b):
    if not _one(conn, "MATCH (x:Character {id: $a})-[:IS_RIVAL]->(y:Character {id: $b}) RETURN x.id", {"a": a, "b": b}):
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:IS_RIVAL]->(y)",
                     {"a": a, "b": b})


def _stress(conn, cid, delta):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.stress, 0)", {"c": cid})
    if row is None:
        return
    conn.execute("MATCH (c:Character {id: $c}) SET c.stress = $s",
                 {"c": cid, "s": max(0, min(100, int(row[0] or 0) + int(delta)))})


def _memory(conn, owner, text, importance, now_min, about=None):
    try:
        from db import memory_gen
        memory_gen.write_moment(conn, owner, text, importance, int(now_min), about_id=about)
    except Exception as exc:
        print(f"[blackmail] memory skipped: {exc}")


def _bump_epoch(conn, *cids):
    try:
        pid = _player(conn)
        if pid in cids:
            from db import matters
            matters.bump_epoch()
    except Exception:
        pass


def _no_llm():
    return os.environ.get("SOVEREIGN_NO_LLM") == "1"


def _bubble():
    try:
        from db import post_engine
        return post_engine._bubble_fort()
    except Exception:
        return None


def _live_place(conn, cid):
    """The fort / settlement a soul STANDS in now (LOCATED_IN walked up), falling back to
    his home (post_engine.place_of_char) only when he has no live anchor. The bed does not
    move when he rides out, so the bed alone is the wrong answer for a visitor."""
    from db import post_engine, word
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": cid})
    if row:
        got = word.place_of(conn, row[0])
        if got:
            return got
    return post_engine.place_of_char(conn, cid)


def _is_minor_or_unknown(conn, cid):
    from db import deeds, ages
    age = deeds.age_now(conn, cid)
    return age is None or ages.is_minor(age)


# ------------------------------------------------------------------------ state

def ensure_schema(conn):
    """DDL, never inside a transaction. The column is also declared in
    schema.POST_BIRTH_MIGRATIONS; this guards a world that predates it."""
    if conn.__dict__.get("_sov_ddl_blackmail"):
        return
    try:
        from db import outfit_store
        if not outfit_store.has_column(conn, "GameState", _COLUMN):
            conn.execute(f"ALTER TABLE GameState ADD {_COLUMN} STRING DEFAULT ''")
    except Exception as exc:
        msg = str(exc).lower()
        if "already exists" not in msg and "duplicate" not in msg:
            print(f"[blackmail] ensure_schema skipped: {exc}")
    conn.__dict__["_sov_ddl_blackmail"] = True


def configure(conn):
    ensure_schema(conn)


def _norm(st):
    if not isinstance(st, dict):
        st = {}
    out = {"cursor_day": int(st.get("cursor_day") or 0)}
    for k in ("holds", "demands", "votes", "silences", "favours", "war_favours"):
        out[k] = st.get(k) if isinstance(st.get(k), dict) else {}
    return out


def load_state(conn) -> dict:
    ensure_schema(conn)
    st = {}
    try:
        row = _one(conn, f"MATCH (g:GameState) RETURN g.{_COLUMN}")
        if row and row[0]:
            st = json.loads(row[0])
    except Exception:
        st = {}
    return _norm(st)


_REPLAY = {"day": 0}      # set by daily_pass while it replays a day: the clock is that day's, not the live one


def save_state(conn, st) -> None:
    ensure_schema(conn)
    st = _norm(st)
    today = 0
    try:
        today = int(_REPLAY["day"]) or _now(conn) // 1440
    except Exception:
        pass
    if today:
        kept = {v.get("bm_id") for v in st["silences"].values() if not v.get("answered")}
        for bid in sorted(st["demands"]):
            d = st["demands"][bid]
            if bid in kept:
                continue            # a live silence still answers to this demand (retaliation reads it)
            if d.get("status") in TERMINAL and today - int(d.get("created_min") or 0) // 1440 > HISTORY_KEEP_DAYS:
                del st["demands"][bid]
        for k_wf in [k for k, v in st["war_favours"].items() if int((v or {}).get("until_day") or 0) < today]:
            del st["war_favours"][k_wf]
    untouched = (not st["cursor_day"] and not any(st[k] for k in ("holds", "demands", "votes", "silences", "favours", "war_favours")))
    blob = "" if untouched else json.dumps(st, separators=(",", ":"), sort_keys=True)
    conn.execute(f"MATCH (g:GameState) SET g.{_COLUMN} = $s", {"s": blob})


def get_demand(conn, bm_id) -> dict | None:
    if isinstance(bm_id, dict):
        bm_id = bm_id.get("id")
    return (load_state(conn)["demands"].get(bm_id or "")) or None


def _store(conn, rec, **upd):
    """Write `rec` (with upd applied) back into the ledger; returns the stored record."""
    st = load_state(conn)
    cur = dict(st["demands"].get(rec["id"]) or rec)
    cur.update(upd)
    st["demands"][cur["id"]] = cur
    save_state(conn, st)
    rec.update(cur)
    return cur


def _hold_key(k, t, d):
    return f"{k}|{t}|{d}"


def _touch_hold(st, knower, target, deed_id, minute):
    key = _hold_key(knower, target, deed_id)
    h = st["holds"].get(key)
    if not h:
        h = {"knower": knower, "target": target, "deed_id": deed_id, "since_min": int(minute),
             "last_demand_day": 0, "complied_count": 0, "refused_count": 0}
        st["holds"][key] = h
    return h


# ------------------------------------------------------------- reading the deeds

def _shame_kinds():
    from db import deeds
    return sorted(k for k, (fam, _c) in deeds.KINDS.items() if fam in deeds.SHAME_FAMILIES)


def _plot_ok(conn, deed):
    """A plot deed is leverage only while its plot is alive and secret (not a public feud)."""
    from db import plots
    p = plots.get_plot(conn, deed.get("ref_id") or "") if deed.get("ref_id") else None
    if not p or p.get("state") not in plots.ACTIVE_STATES:
        return False
    return not (p.get("aim") == "feud" and int(p.get("secrecy") or 0) <= 0)


def _secret_deed(conn, deed, cast=None):
    from db import deeds
    # User's rule (WP-TRUTH): tales and true deeds alike can be held as leverage.
    if not deed or deed.get("absolved"):
        return False
    if (deed.get("kind") or "") in _PLOT_KINDS and not _plot_ok(conn, deed):
        return False
    if cast is None:
        return bool(deeds.is_secret(conn, deed))
    if deeds.blameless(deed) or not deeds.is_shameful(deed):
        return False
    return bool(deeds.little_known({c for c, _r in cast}, deeds.knowers_all(conn, deed["id"])))


def _deeds_bulk(conn, ids):
    from db import deeds
    return {r[0]: deeds._as_deed(r) for r in _rows(
        conn, f"MATCH (d:Deed) WHERE d.id IN $ids RETURN {deeds._DEED_COLS}", {"ids": sorted(ids)})} if ids else {}


def _minor_map(conn, cids):
    from db import ages, deeds, drama_engine
    out = {c: True for c in cids}
    if cids:
        try:
            g = drama_engine.date_of_abs(deeds._now(conn))
            for cid, dob in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob",
                                  {"ids": sorted(cids)}):
                if dob is not None:
                    out[cid] = ages.is_minor(g.year - dob.year - ((g.month, g.day) < (dob.month, dob.day)))
        except Exception:
            pass
    return out


def _active_pairs(st):
    out = {}
    for b, r in sorted(st["demands"].items()):
        if r.get("status") in UNRESOLVED:
            out.setdefault((r.get("from_cid"), r.get("to_cid")), b)
    return out


def _severity(deed):
    kind = deed.get("kind") or ""
    ck = deed.get("crime_key") or ""
    if kind in _HIGH_KINDS or ck in _HIGH_CRIMES:
        return 3
    if ck in ("adultery", "against_nature") or "married_other" in (deed.get("facts") or []) or kind in _MID_KINDS:
        return 2
    return 1


def deed_line(conn, knower_cid, deed_id) -> str:
    """The deed as THIS soul would name it (the existing clause: justice_api.deed_sentence,
    falling back to deed_witness.plain)."""
    from db import deeds
    deed = deeds.get(conn, deed_id) if isinstance(deed_id, str) else deed_id
    if not deed:
        return ""
    try:
        import justice_api
        s = justice_api.deed_sentence(conn, deed, knower_cid)
        if s:
            return s
    except Exception:
        pass
    try:
        from db import deed_witness
        return deed_witness.plain(conn, deed)
    except Exception:
        return ""


def _knower_candidates(conn, knower_ids=None, target=None, limit=None, kinds_only=False):
    """[(knower, target, deed_id, minute, via, belief)] over KNOWS_DEED x
    (INVOLVED_IN union ALLEGED_IN) for the doers (user's rule, WP-TRUTH: tales
    are included alongside true deeds). kinds_only prefilters to shaming kinds
    / crimes so public deeds (a herald's cry, a wedding) cannot drown the scan."""
    from db import deeds
    wc = deeds.has_word_cols(conn)
    rels = ["INVOLVED_IN"]
    if deeds.has_alleged_in(conn):
        rels.append("ALLEGED_IN")
    belief = "coalesce(kd.belief, '')" if wc else "''"
    out = []
    for rel in rels:
        q = (f"MATCH (k:Character)-[kd:KNOWS_DEED]->(d:Deed)<-[inv:{rel}]-(t:Character) "
             "WHERE coalesce(k.is_dead, false) = false AND coalesce(t.is_dead, false) = false "
             "AND k.id <> t.id AND coalesce(d.absolved, false) = false "
             "AND inv.role IN ['actor', 'partner', 'turner'] "
             "AND NOT (coalesce(kd.via, '') IN $unk) ")
        p = {"unk": list(deeds.UNKNOWN_DOER_VIAS)}
        if knower_ids is not None:
            q += "AND k.id IN $ks "
            p["ks"] = sorted(knower_ids)
        else:
            q += "AND NOT ('Player' IN k.roles) "
        if target:
            q += "AND t.id = $t "
            p["t"] = target
        if wc:
            q += "AND coalesce(kd.hushed_by, '') <> t.id "
        if kinds_only:
            q += ("AND (d.kind IN $kinds OR coalesce(d.crime_key, '') <> '' "
                  "OR coalesce(d.facts, '') CONTAINS 'married_other') ")
            p["kinds"] = _shame_kinds()
        q += (f"RETURN k.id, t.id, d.id, d.minute, coalesce(kd.via, ''), {belief} "
              "ORDER BY d.minute DESC, k.id ASC, d.id ASC")
        if limit:
            q += f" LIMIT {int(limit)}"
        out.extend(_rows(conn, q, p))
    if len(rels) > 1 and out:
        out.sort(key=lambda r: (-int(r[3] or 0), str(r[0] or ""), str(r[2] or "")))
        if limit:
            out = out[:int(limit)]
    return out


def blackmailable_deeds(conn, knower_cid: str, target_cid: str | None = None, *,
                        st: dict | None = None, pid: str | None = None,
                        prefetched_rows: list | None = None,
                        include_prose: bool = True, ctx: dict | None = None) -> list[dict]:
    """The secret deeds (or tales) `knower_cid` KNOWS that a living adult doer would not have known
    he knew: [{deed_id, kind, crime_key, target_cid, target_name, sentence, via, belief,
    severity, extort_count, active_demand_id}], newest first. Excludes a knower who is a doer
    or who abetted it (a 'concealment' deed on it), minors / unknown ages, hushed-by-the-target
    rows, absolved and public deeds."""
    from db import deeds
    if not knower_cid:
        return []
    c = {} if ctx is None else ctx
    minor = c.setdefault("minor", {})
    if knower_cid not in minor:
        minor[knower_cid] = _is_minor_or_unknown(conn, knower_cid)
    if minor[knower_cid]:
        return []
    rows = _knower_candidates(conn, [knower_cid], target_cid) if prefetched_rows is None else prefetched_rows
    if not rows:
        return []
    st = load_state(conn) if st is None else st
    nm = deeds.viewer_namer(conn, knower_cid) if include_prose else None
    ids = sorted({r[2] for r in rows})
    abetted = c["abet"].get(knower_cid, ()) if "abet" in c else {r[0] for r in _rows(
        conn, "MATCH (k:Character {id: $k})-[:INVOLVED_IN]->(c:Deed) WHERE c.kind = 'concealment' "
              "AND c.ref_id IN $ids RETURN c.ref_id ORDER BY c.ref_id", {"k": knower_cid, "ids": ids})}
    cast = c.setdefault("cast", {})
    miss_c = [i for i in ids if i not in cast]
    if miss_c:
        cast.update(deeds.cast_bulk(conn, miss_c))
    cache, ring_of = c.setdefault("secret", {}), c.setdefault("ring_of", {})
    active_pairs = c["active"] if "active" in c else _active_pairs(st)
    # FIX-A: an NPC stakes no extortion on a matter he only half-believes ('heard': an
    # acquittal leaves its audience doubting, a tale and a true deed alike); the lord may
    is_lord = knower_cid == (_player(conn) if pid is None else pid)
    wc_bm = c["wc"] if "wc" in c else deeds.has_word_cols(conn)
    cand_rows = []
    for _k, t, did, _m, via, belief in rows:
        if (via or "") in deeds.UNKNOWN_DOER_VIAS:
            continue
        bel_eff = deeds.belief_of(via or "", belief or "") if wc_bm else "believed"
        if bel_eff == "disbelieved" or (bel_eff == "heard" and not is_lord):
            continue
        if did in abetted or any(ch == knower_cid for ch, _r in cast.get(did, ())):
            continue
        if t not in minor:
            minor[t] = _is_minor_or_unknown(conn, t)
        if not minor[t]:
            cand_rows.append((t, did, via, belief))
    miss_d = sorted({did for _t, did, _v, _b in cand_rows if did not in cache})
    if miss_d:
        deed_map = _deeds_bulk(conn, miss_d)
        for did in miss_d:
            d = deed_map.get(did)
            cache[did] = d if d and _secret_deed(conn, d, cast.get(did, ())) else None
    out, seen = [], set()
    for t, did, via, belief in cand_rows:
        if (did, t) in seen:
            continue
        deed = cache.get(did)
        if not deed:
            continue
        if (deed.get("kind") or "") in _PLOT_KINDS:
            from db import plots as _plots_bm
            if t not in _plots_bm.exposed_doers_of_deed(conn, deed, cast.get(did, ())):
                continue            # ring compartmentalisation: a pledge exposes only its supporter
            # A sworn member never holds his own ring's deed over another of it: refused, the
            # exposure would hang him with them (11-04, court_plots_handoff HH.5: the supporter
            # blackmailed his leader with plot_begun, was refused, and pressed the plot into the
            # light). Betraying a ring is plots' 'informed' lane.
            if did not in ring_of:
                ring_of[did] = {m["cid"] for m in _plots_bm.members_of(conn, deed.get("ref_id") or "")}
            if knower_cid in ring_of[did]:
                continue
        seen.add((did, t))
        hold = st["holds"].get(_hold_key(knower_cid, t, did)) or {}
        out.append({"deed_id": did, "kind": deed.get("kind") or "", "crime_key": deed.get("crime_key") or "",
                    "target_cid": t, "target_name": nm(t) if nm else "",
                    "sentence": deed_line(conn, knower_cid, deed) if include_prose else "",
                    "via": via, "belief": belief, "severity": _severity(deed),
                    "extort_count": int(hold.get("complied_count", 0)) + int(hold.get("refused_count", 0)),
                    "active_demand_id": active_pairs.get((knower_cid, t), "")})
    return out


# ------------------------------------------------------------------ purses & asks

def _top_tid(conn, cid):
    try:
        from db import lieges
        return lieges.top_title(conn, cid)
    except Exception:
        return None


def _liquid(conn, cid):
    """personal coin + (a landed ruler's) title treasury."""
    from db import purse
    n = int(purse.balance(conn, ("char", cid)) or 0)
    tid = _top_tid(conn, cid)
    if tid:
        n += int(purse.balance(conn, ("title", tid)) or 0)
    return n


def _station(conn, cid):
    if _top_tid(conn, cid):
        return "ruler"
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_noble, false)", {"c": cid})
    return "noble" if row and row[0] else "commoner"


def coin_ask_for(conn, from_cid, to_cid, deed, extort_n=1) -> int:
    """What the blackmailer asks in coin: the deed's weight, clamped by the target's station
    and means, sharpened by greed and by each repeat."""
    from db import deeds
    deed = deeds.get(conn, deed) if isinstance(deed, str) else deed
    base = {3: 60, 2: 35, 1: 15}[_severity(deed or {})]
    liquid = _liquid(conn, to_cid)
    st = _station(conn, to_cid)
    if st == "ruler":
        ask = max(25, min(250, max(base * 2, liquid // 8)))
    elif st == "noble":
        ask = max(10, min(120, max(base, liquid // 5)))
    else:
        ask = max(4, min(40, min(base, max(4, liquid // 3))))
    if "Greedy" in _traits(conn, from_cid):
        ask = int(round(ask * 1.35))
    if extort_n >= 2:
        ask = int(round(ask * (1.0 + 0.15 * min(extort_n - 1, 3))))
    return max(1, min(MAX_AMOUNT, int(ask)))


def _silence_candidates(conn, from_cid, to_cid, *, include_prose=True,
                        cast_cache=None, mine_plots=None, first_only=False):
    """Deeds (or tales) `to_cid` KNOWS that expose `from_cid` (or his plot) and could be hushed."""
    from db import deeds, plots
    wc = deeds.has_word_cols(conn)
    w_clauses = ["NOT (coalesce(kd.via, '') IN $unk)"]
    if wc:
        w_clauses.append("coalesce(kd.hushed_by, '') = ''")
        w_clauses.append("coalesce(kd.belief, '') <> 'disbelieved'")
    where_s = "WHERE " + " AND ".join(w_clauses) + " "
    rows = _rows(conn, "MATCH (t:Character {id: $t})-[kd:KNOWS_DEED]->(d:Deed) "
                       f"{where_s}RETURN d.id ORDER BY d.minute DESC, d.id ASC",
                 {"t": to_cid, "unk": list(deeds.UNKNOWN_DOER_VIAS)})
    ids = [r[0] for r in rows]
    if not ids:
        return []
    if cast_cache is not None:
        miss = [i for i in ids if i not in cast_cache]
        if miss:
            cast_cache.update(deeds.cast_bulk(conn, miss))
        cast = cast_cache
    else:
        cast = deeds.cast_bulk(conn, ids)
    active = plots.plots_of(conn, from_cid, active_only=True) if mine_plots is None else mine_plots
    mine = {p["id"] for p in active}
    out = []
    for did in ids:
        c = cast.get(did, ())
        if any(x == to_cid for x, _r in c):
            continue
        exposes = any(x == from_cid and r in ("actor", "partner", "turner") for x, r in c)
        deed = None
        if not exposes and mine:
            deed = deeds.get(conn, did)
            exposes = bool(deed and (deed.get("kind") or "") in _PLOT_KINDS and deed.get("ref_id") in mine)
        if not exposes:
            continue
        deed = deed or deeds.get(conn, did)
        if deed and _secret_deed(conn, deed, cast=c):
            out.append({"deed_id": did, "sentence": deed_line(conn, to_cid, deed) if include_prose else ""})
            if first_only:
                break
    return out


def _councillor_ids(conn, lord):
    try:
        from db import council_session, post_engine
        fort = post_engine.place_of_char(conn, lord)
        seated, _ex = council_session.attendees(conn, fort, lord)
        return {str(m.get("cid") or m.get("id") or "") for m in seated} - {""}
    except Exception:
        return set()


def _vote_motions(conn, from_cid, to_cid):
    try:
        from db import matters
        t = matters.council_title(conn)
        if not t or from_cid != (t.get("holder") or "") or to_cid not in _councillor_ids(conn, from_cid):
            return []
        tid = t["id"]
        out = []
        for item in matters.agenda(conn, tid):
            out.append({"title_id": tid, "motion_key": matters.motion_key(item.get("kind"), item.get("args")),
                        "line": matters.item_line(conn, item), "sides": ["for", "against"]})
        return out
    except Exception as exc:
        print(f"[blackmail] vote options skipped: {exc}")
        return []


def demand_options(conn, from_cid: str, to_cid: str, deed_id: str) -> dict:
    """Which of the four demand kinds are actionable now for (from_cid, to_cid, deed_id):
      coin    {enabled, recommended, tiers [half, ask, heavy], target_can_pay}
      silence {enabled, deeds [{deed_id, sentence}]}
      vote    {enabled, motions [{title_id, motion_key, line, sides}]}
      favour  {enabled, options [{subtype 'join_plot'|'owed_favour', plot_id, aim, kind, label}],
               owed_by_target (bool: to_cid already owes from_cid a favour to redeem)}"""
    from db import deeds, plots
    st = load_state(conn)
    hold = st["holds"].get(_hold_key(from_cid, to_cid, deed_id)) or {}
    n = int(hold.get("complied_count", 0)) + int(hold.get("refused_count", 0)) + 1
    ask = coin_ask_for(conn, from_cid, to_cid, deed_id, n)
    half, heavy = max(2, ask // 2), int(round(ask * 1.5))
    mine_plots = plots.plots_of(conn, from_cid, active_only=True)
    sil = _silence_candidates(conn, from_cid, to_cid, mine_plots=mine_plots)
    motions = _vote_motions(conn, from_cid, to_cid)
    theirs = {p["id"] for p in plots.plots_of(conn, to_cid, active_only=False)}
    fav = []
    for p in mine_plots:
        if p["id"] in theirs or p.get("target_id") == to_cid:
            continue
        if p.get("aim") == "feud" and int(p.get("secrecy") or 0) <= 0:
            continue
        fav.append({"subtype": "join_plot", "plot_id": p["id"], "aim": p.get("aim") or "",
                    "kind": p.get("kind") or "", "label": "Join my plot"})
    fav.append({"subtype": "owed_favour", "plot_id": "", "aim": "", "kind": "", "label": "Owe a favour"})
    return {"coin": {"enabled": True, "recommended": ask, "tiers": [half, ask, heavy],
                     "target_can_pay": _liquid(conn, to_cid) >= half},
            "silence": {"enabled": bool(sil), "deeds": sil},
            "vote": {"enabled": bool(motions), "motions": motions},
            "favour": {"enabled": True, "options": fav,
                       "owed_by_target": f"{to_cid}|{from_cid}" in st["favours"]}}


def hold_leverage(conn, knower_cid: str, deed_id: str, doers, minute: int, live: dict | None = None) -> list[str]:
    """A witness chose 'leverage': record the hold on each living adult doer. In the player's
    keep, an enriched knower with a model is asked on the mind lane whether to press a demand
    now (reaction_lane kind 'blackmail_ask'). Returns the target cids held."""
    from db import deeds
    if deeds.via_of(conn, knower_cid, deed_id) in deeds.UNKNOWN_DOER_VIAS:
        return []
    targets = []
    st = load_state(conn)
    for t in doers or ():
        if not t or t == knower_cid or not _alive(conn, t) or _is_minor_or_unknown(conn, t):
            continue
        _touch_hold(st, knower_cid, t, deed_id, minute)
        targets.append(t)
    if targets:
        save_state(conn, st)
    if targets and live is not None and not _no_llm():
        try:
            from db import reaction_lane
            if reaction_lane.enriched(conn, knower_cid) and _live_place(conn, knower_cid) == _bubble():
                reaction_lane.request(conn, knower_cid, "blackmail_ask",
                                      {"deed_id": deed_id, "targets": list(targets), "day": int(minute) // 1440},
                                      int(minute))
        except Exception as exc:
            print(f"[blackmail] ask not queued: {exc}")
    return targets


# --------------------------------------------------------------------- the demand

def _validate_kind(conn, from_cid, to_cid, deed_id, kind, a):
    """-> (ok, why, normalised kwargs)."""
    if kind not in DEMAND_KINDS:
        return False, "That is not a demand that can be made.", {}
    if kind == "tell":
        ab = a.get("about") if isinstance(a.get("about"), dict) else {}
        ak = str(a.get("about_kind") or ab.get("kind") or "").strip().lower()
        ai = str(a.get("about_id") or ab.get("id") or "").strip()
        # never the pressed soul, never the asker himself (the lord asking after himself); the chip
        # wraps the reason in asterisks, so the shown line is "*You have no such matter or name to ask of.*"
        if (ak not in ("case", "person") or not ai or ai in (to_cid, from_cid)
                or not _about_known(conn, from_cid, ak, ai)):
            return False, "You have no such matter or name to ask of.", {}
        return True, "", {"about_kind": ak, "about_id": ai}
    opts = demand_options(conn, from_cid, to_cid, deed_id)
    if kind == "coin":
        amt = int(a.get("amount") or 0) or opts["coin"]["recommended"]
        if not (1 <= amt <= MAX_AMOUNT):
            return False, "That sum cannot be asked.", {}
        return True, "", {"amount": amt}
    if kind == "silence":
        sid = a.get("silence_deed_id") or ""
        if sid not in {d["deed_id"] for d in opts["silence"]["deeds"]}:
            return False, "There is no matter of yours for them to keep silent on.", {}
        return True, "", {"silence_deed_id": sid}
    if kind == "vote":
        side = a.get("vote_side") or "for"
        m = next((x for x in opts["vote"]["motions"]
                  if x["title_id"] == a.get("title_id") and x["motion_key"] == a.get("motion_key")), None)
        if not m or side not in ("for", "against"):
            return False, "That motion is not before the council.", {}
        return True, "", {"title_id": m["title_id"], "motion_key": m["motion_key"],
                          "motion_line": m["line"], "vote_side": side}
    pid = a.get("plot_id") or ""
    if pid and pid not in {o["plot_id"] for o in opts["favour"]["options"] if o["subtype"] == "join_plot"}:
        return False, "That plot cannot take them.", {}
    return True, "", {"plot_id": pid}


def _about_known(conn, knower_cid, kind, aid):
    """cases C6a: is the subject of a 'tell' demand still known to the blackmailer (a case he knows of and
    that is still open; a person whose name he knows)? Fail-soft False."""
    try:
        if kind == "case":
            import cases_api
            return any(c.get("case_id") == aid for c in cases_api.known_cases(conn, knower_cid))
        if kind == "person":
            from db import deeds
            return bool(_name(conn, aid)) and deeds.viewer_namer(conn, knower_cid).knows(aid)
    except Exception as exc:
        print(f"[blackmail] tell subject unread: {exc}")
    return False


def validate_letter_demand(conn, from_cid, to_cid, spec) -> tuple[bool, str]:
    """Check a demand carried by a letter (post_api SendRequest.blackmail) BEFORE it is sealed:
    -> (ok, why). spec = {deed_id, demand, amount?, silence_deed_id?, title_id?, motion_key?,
    vote_side?, plot_id?}. `why` is a plain sentence for an HTTP 400 when not ok."""
    spec = spec or {}
    deed = next((d for d in blackmailable_deeds(conn, from_cid, to_cid, include_prose=False)
                 if d["deed_id"] == spec.get("deed_id")), None)
    if not deed:
        return False, "That secret is not yours to hold over them."
    if deed["active_demand_id"]:
        return False, "A demand of yours already stands with them."
    ok, why, _kw = _validate_kind(conn, from_cid, to_cid, deed["deed_id"], spec.get("demand") or "", spec)
    return ok, why


def open_demand_from_spec(conn, from_cid, to_cid, spec, *, via, now_min, letter_id="", status="open") -> dict:
    """open_demand with the letter-spec keys of validate_letter_demand mapped for the caller."""
    spec = spec or {}
    kind = spec.get("demand") or ""
    ok, why, kw = _validate_kind(conn, from_cid, to_cid, spec.get("deed_id") or "", kind, spec)
    if not ok:
        return {"ok": False, "reason": why}
    return open_demand(conn, from_cid, to_cid, spec.get("deed_id") or "", kind, via=via, now_min=now_min,
                       letter_id=letter_id, status=status, **kw)


def open_demand(conn, from_cid: str, to_cid: str, deed_id: str, demand_kind: str, *, via: str, now_min: int,
                amount: int = 0, silence_deed_id: str = "", title_id: str = "", motion_key: str = "",
                motion_line: str = "", vote_side: str = "for", plot_id: str = "", letter_id: str = "",
                status: str = "open", about_kind: str = "", about_id: str = "",
                _prevalidated: bool = False, _st: dict | None = None) -> dict:
    """Stand a demand. -> {"ok": True, "demand": rec} or {"ok": False, "reason": str}.
    DemandRecord keys: id, from_cid, to_cid, deed_id, demand_kind, amount, silence_deed_id,
    title_id, motion_key, motion_line, vote_side, plot_id, via ('in_person'|'letter'), status
    ('approaching'|'in_flight'|'open'|'reply_in_flight'|'complied'|'refused'|'lapsed'),
    reply_choice, coins_escrowed (always False: coin moves when the answer lands), letter_id,
    reply_letter_id, created_min, delivered_min, due_day, extort_n, extorted_deed_id."""
    if _prevalidated:
        kw = {"amount": amount, "silence_deed_id": silence_deed_id, "title_id": title_id,
              "motion_key": motion_key, "motion_line": motion_line, "vote_side": vote_side,
              "plot_id": plot_id, "about_kind": about_kind, "about_id": about_id}
    else:
        deed = next((d for d in blackmailable_deeds(conn, from_cid, to_cid, include_prose=False)
                     if d["deed_id"] == deed_id), None)
        if not deed:
            return {"ok": False, "reason": "That secret is not theirs to be pressed with."}
        if deed["active_demand_id"]:
            return {"ok": False, "reason": "A demand of yours already stands with them."}
        ok, why, kw = _validate_kind(conn, from_cid, to_cid, deed_id, demand_kind,
                                     {"amount": amount, "silence_deed_id": silence_deed_id, "title_id": title_id,
                                      "motion_key": motion_key, "vote_side": vote_side, "plot_id": plot_id,
                                      "about_kind": about_kind, "about_id": about_id})
        if not ok:
            return {"ok": False, "reason": why}
    st = load_state(conn) if _st is None else _st
    hold = _touch_hold(st, from_cid, to_cid, deed_id, now_min)
    n = int(hold["complied_count"]) + int(hold["refused_count"]) + 1
    bid = f"bm_{zlib.crc32(f'{from_cid}|{to_cid}|{deed_id}|{int(now_min)}'.encode()) & 0xffffffff:08x}"
    while bid in st["demands"]:
        bid += "x"
    rec = {"id": bid, "from_cid": from_cid, "to_cid": to_cid, "deed_id": deed_id, "demand_kind": demand_kind,
           "amount": int(kw.get("amount", 0)), "silence_deed_id": kw.get("silence_deed_id", ""),
           "title_id": kw.get("title_id", ""), "motion_key": kw.get("motion_key", ""),
           "motion_line": kw.get("motion_line", ""), "vote_side": kw.get("vote_side", "") if demand_kind == "vote" else "",
           "plot_id": kw.get("plot_id", ""), "about_kind": kw.get("about_kind", ""),
           "about_id": kw.get("about_id", ""), "via": via, "status": status, "reply_choice": "",
           "coins_escrowed": False, "letter_id": letter_id or "", "reply_letter_id": "",
           "created_min": int(now_min), "delivered_min": int(now_min) if status == "open" else 0,
           "due_day": (int(now_min) // 1440 + RESPONSE_DUE_DAYS) if status == "open" else 0,
           "extort_n": n, "extorted_deed_id": ""}
    hold["last_demand_day"] = int(now_min) // 1440
    st["demands"][bid] = rec
    save_state(conn, st)
    _bump_epoch(conn, from_cid, to_cid)
    return {"ok": True, "demand": rec}


def _open_it(conn, rec, now_min):
    return _store(conn, rec, status="open", delivered_min=int(now_min),
                  due_day=int(now_min) // 1440 + RESPONSE_DUE_DAYS)


def activate_face_to_face(conn, member_ids, viewer_cid: str, now_min: int) -> list[dict]:
    """Face-to-face contact: every 'approaching' demand between `member_ids` and `viewer_cid`
    (either way) becomes 'open'. -> all OPEN demands between them."""
    members = set(member_ids or ())
    out = []
    for bid, r in sorted(load_state(conn)["demands"].items()):
        pair = (r["from_cid"] in members and r["to_cid"] == viewer_cid) or \
               (r["to_cid"] in members and r["from_cid"] == viewer_cid)
        if not pair:
            continue
        if r["status"] == "approaching":
            r = _open_it(conn, r, now_min)
            _bump_epoch(conn, r["from_cid"], r["to_cid"])
        if r["status"] == "open":
            out.append(r)
    return out


def activate_scene_demand(conn, from_cid: str, to_cid: str, now_min: int) -> dict | None:
    """npc_scene opened between two souls: the in-person demand from `from_cid` to `to_cid`
    ('approaching' or 'open') becomes/stays 'open'. -> the record or None."""
    for bid, r in sorted(load_state(conn)["demands"].items()):
        if r["from_cid"] == from_cid and r["to_cid"] == to_cid and r["via"] == "in_person" \
                and r["status"] in ("approaching", "open"):
            return _open_it(conn, r, now_min) if r["status"] == "approaching" else r
    return None


def active_in_person_for_speaker(conn, speaker_id: str, member_ids) -> dict | None:
    """The OPEN in-person demand a speaker is in, within a talk of `member_ids`:
    a copy of the record plus "role": "target" (the speaker is the one pressed, by a member)
    or "holder" (the speaker is the blackmailer, pressing a member). Target wins."""
    members = set(member_ids or ())
    best = None
    for bid, r in sorted(load_state(conn)["demands"].items()):
        if r["status"] != "open":
            continue
        if r["to_cid"] == speaker_id and r["from_cid"] in members:
            return dict(r, role="target")
        if r["from_cid"] == speaker_id and r["to_cid"] in members and best is None:
            best = dict(r, role="holder")
    return best


# -------------------------------------------------------------- reading a demand

def can_comply(conn, bm_id_or_rec) -> tuple[bool, str]:
    rec = bm_id_or_rec if isinstance(bm_id_or_rec, dict) else get_demand(conn, bm_id_or_rec)
    if not rec:
        return False, "There is no such demand."
    k = rec["demand_kind"]
    if k == "coin":
        if _liquid(conn, rec["to_cid"]) < int(rec["amount"]):
            return False, "You lack the coin demanded."
    elif k == "silence":
        from db import deeds
        if not deeds.get(conn, rec["silence_deed_id"]):
            return False, "There is nothing left to keep silent on."
    elif k == "vote":
        from db import matters
        keys = {matters.motion_key(i.get("kind"), i.get("args")) for i in matters.agenda(conn, rec["title_id"])}
        if rec["motion_key"] not in keys:
            return False, "That motion is no longer before the council."
    elif k == "favour" and rec.get("plot_id"):
        from db import plots
        p = plots.get_plot(conn, rec["plot_id"])
        if not p or p.get("state") not in plots.ACTIVE_STATES:
            return False, "That plot is no more."
    elif k == "tell" and rec.get("about_kind") == "case":
        import cases_api
        from db import justice_engine as je
        c = je.case_of(conn, rec.get("about_id") or "")
        if not c or c.get("state") not in cases_api.KNOWN_STATES:
            return False, "That matter is closed."
    return True, ""


def demand_line(conn, rec, viewer_cid="") -> str:
    """The concrete price, addressed to the one pressed: '{n} pence', 'your voice for {motion}',
    'to join {leader}'s plot against {target}', 'that you say nothing of {matter}', 'a favour,
    to be named'."""
    k = rec["demand_kind"]
    if k == "coin":
        return f"{int(rec['amount'])} pence"
    if k == "vote":
        return f"your voice {rec.get('vote_side') or 'for'} {rec.get('motion_line') or 'the motion'}"
    if k == "silence":
        return f"that you say nothing of {deed_line(conn, rec['to_cid'], rec['silence_deed_id'])}"
    if k == "tell":     # cases C6a: the subject in the words of the VIEWER (never a name he does not know,
        from db import testimony     # and never a hint whether the pressed soul knows it)
        return ("that you tell all you know of "
                + (testimony.about_words(conn, viewer_cid or rec['to_cid'], rec.get('about_kind') or '',
                                         rec.get('about_id') or '') or 'it'))
    if rec.get("plot_id"):
        from db import deeds, plots
        p = plots.get_plot(conn, rec["plot_id"]) or {}
        nm = deeds.viewer_namer(conn, viewer_cid or rec["to_cid"])
        return f"to join {nm(p.get('leader_id') or rec['from_cid'])}'s plot against {nm(p.get('target_id') or '')}"
    return "a favour, to be named"


def _signed_namer(conn, viewer_cid, signer_cid):
    """viewer_namer for a SIGNED letter's reader: the reader's own knowledge (so the body never
    names a third party the reader cannot, nor unmasks an unseen biter), except that the signer
    is named - the hand under it introduces him (user 11-03: 'they need to introduce their actual
    name even if I don't know them'). A mask on the pair (V9) still veils him."""
    from db import deeds, name_knowledge
    nm = deeds.viewer_namer(conn, viewer_cid)
    if not signer_cid or not viewer_cid or name_knowledge.is_masked(viewer_cid, signer_cid):
        return nm
    raw = deeds.viewer_namer(conn, "")

    def named(cid):
        return raw(cid) if cid == signer_cid else nm(cid)
    return named


def narrate_demand(conn, rec: dict, viewer_cid: str) -> str:
    """The demand in third-person instrument terms (never a spoken line). Rendered for
    `viewer_cid`; the blackmailer (who signs it) is always named to its addressee."""
    signed = rec.get("via") == "letter"         # face to face, no hand introduces him
    nm = _signed_namer(conn, viewer_cid, rec["from_cid"] if signed and viewer_cid == rec["to_cid"] else "")
    # the deed clause is a whole sentence ('... in 1064.'): drop its stop before ', and'
    return (f"{nm(rec['from_cid'])} holds that {deed_line(conn, viewer_cid, rec['deed_id']).rstrip().rstrip('.')}, and sets this price "
            f"on keeping it close: {demand_line(conn, rec, viewer_cid)}. Refused, the matter will be carried to "
            f"those it would hurt most.")


def narrate_reply(conn, rec: dict, choice: str, viewer_cid: str) -> str:
    """The answer, rendered for `viewer_cid`; the answerer (who signs it) is always named to
    the blackmailer, and the blackmailer to the answerer (his demand came signed)."""
    signer = "" if rec.get("via") != "letter" else (
        rec["to_cid"] if viewer_cid == rec["from_cid"] else
        rec["from_cid"] if viewer_cid == rec["to_cid"] else "")
    nm = _signed_namer(conn, viewer_cid, signer)
    ans = "yields to the demand" if choice == "comply" else "refuses the demand"
    return f"{nm(rec['to_cid'])} {ans} made by {nm(rec['from_cid'])}: {demand_line(conn, rec, viewer_cid)}."


def _view(conn, rec, viewer):
    ok, why = can_comply(conn, rec)
    from db import deeds
    nm = deeds.viewer_namer(conn, viewer)
    return {"id": rec["id"], "matter_id": f"blackmail:{rec['id']}", "from_cid": rec["from_cid"],
            "from_name": nm(rec["from_cid"]), "to_cid": rec["to_cid"], "demand_kind": rec["demand_kind"],
            "amount": rec["amount"], "deed_line": deed_line(conn, viewer, rec["deed_id"]),
            "demand_line": demand_line(conn, rec, viewer), "extort_n": rec["extort_n"], "status": rec["status"],
            "via": rec["via"], "due_day": rec["due_day"], "can_comply": ok, "why_cannot": why,
            "terms": narrate_demand(conn, rec, viewer)}


def open_demands_on(conn, cid: str) -> list[dict]:
    """ONLY demands that have reached `cid` (status 'open'): never an approaching walk-up or a
    letter still on the road. Views (see _view keys), oldest first."""
    return [_view(conn, r, cid) for _b, r in sorted(load_state(conn)["demands"].items(),
                                                    key=lambda kv: (kv[1]["created_min"], kv[0]))
            if r["to_cid"] == cid and r["status"] == "open"]


def open_demands_on_player_in_parley(conn, pid: str, member_ids) -> list[dict]:
    members = set(member_ids or ())
    return [v for v in open_demands_on(conn, pid) if v["from_cid"] in members]


def letter_view(conn, letter: dict, viewer_cid: str) -> dict | None:
    """What a letter's reader sees of a blackmail demand/reply it carries. The addressee gets
    {kind 'demand', bm_id, matter_id, status, terms, can_comply, why_cannot, due_day}; the
    sender his reply {kind 'reply', bm_id, choice, terms}; the sender of a demand a read-only
    status (no chips); a third party None."""
    bid = letter.get("blackmail_demand") or letter.get("blackmail_reply")
    rec = get_demand(conn, bid) if bid else None
    if not rec or letter.get("blackmail_exposure"):
        return None
    if letter.get("blackmail_demand"):
        if letter.get("recipient_cid") == viewer_cid and letter.get("sender_cid") != viewer_cid:
            ok, why = can_comply(conn, rec)
            return {"kind": "demand", "bm_id": rec["id"], "matter_id": f"blackmail:{rec['id']}",
                    "status": rec["status"], "terms": narrate_demand(conn, rec, viewer_cid),
                    "can_comply": ok and rec["status"] == "open", "why_cannot": why, "due_day": rec["due_day"]}
        if letter.get("sender_cid") == viewer_cid:
            return {"kind": "demand_sent", "bm_id": rec["id"], "status": rec["status"],
                    "terms": narrate_demand(conn, rec, viewer_cid)}
        return None
    if letter.get("recipient_cid") == viewer_cid:
        return {"kind": "reply", "bm_id": rec["id"], "choice": rec["reply_choice"] or rec["status"],
                "terms": narrate_reply(conn, rec, rec["reply_choice"] or "refuse", viewer_cid)}
    return None


def player_leverage_view(conn, pid: str) -> dict:
    """What the player HOLDS: {"secrets": blackmailable_deeds (each with 'options'),
    "demands": his own outbound demands (all statuses, newest first), "votes": votes bound
    to him, "silences": silences owed to him, "favours": favours owed to him}."""
    st = load_state(conn)
    from db import deeds
    nm = deeds.viewer_namer(conn, pid)
    secrets = []
    for d in blackmailable_deeds(conn, pid):
        if not d["active_demand_id"]:
            d = dict(d, options=demand_options(conn, pid, d["target_cid"], d["deed_id"]))
        secrets.append(d)
    mine = [r for r in st["demands"].values() if r["from_cid"] == pid]
    # C7 UI: the deed each price was put on, worded for the lord (the Leverage bucket's rows)
    return {"secrets": secrets,
            "demands": [dict(r, to_name=nm(r["to_cid"]), deed_line=deed_line(conn, pid, r["deed_id"])) for r in
                        sorted(mine, key=lambda r: (-r["created_min"], r["id"]))],
            "votes": [dict(v, voter_name=nm(v["voter"])) for _k, v in sorted(st["votes"].items()) if v["by"] == pid],
            "silences": [dict(v, silenced_name=nm(v["silenced"]),
                              silence_line=deed_line(conn, pid, v["silence_deed_id"]))
                         for _k, v in sorted(st["silences"].items()) if v["by"] == pid],
            "favours": [dict(v, debtor_name=nm(v["debtor"]), **_favour_uses(conn, pid, v["debtor"], nm))
                        for _k, v in sorted(st["favours"].items()) if v["creditor"] == pid]}


def _favour_uses(conn, pid: str, debtor: str, nm) -> dict:
    """C7 UI (the Call in a favour button): what the favour could be called in FOR right now, as redeem_favour will
    accept it - the lord's own live plots the debtor is not in and does not stand against ({plot_id, aim_label,
    target_name}), and the motions before the lord's council with the debtor seated at it (_vote_motions).
    Read-only."""
    plots_out = []
    try:
        from db import plots, plot_schemes
        theirs = {p["id"] for p in plots.plots_of(conn, debtor, active_only=False)}
        for p in plots.plots_of(conn, pid, roles=("leader",), active_only=True):
            if p["id"] in theirs or p.get("target_id") == debtor or p.get("state") not in plots.ACTIVE_STATES:
                continue
            plots_out.append({"plot_id": p["id"],
                              "aim_label": plot_schemes.AIM_LABELS.get((p.get("kind"), p.get("aim")), "Your scheme"),
                              "target_name": nm(p["target_id"]) if p.get("target_id") else ""})
    except Exception as exc:
        print(f"[blackmail] favour plot uses skipped: {exc}")
    return {"plots": plots_out, "motions": _vote_motions(conn, pid, debtor)}


def demands_on_player_view(conn, pid: str) -> dict:
    """What has REACHED the player: {"open": open demands (views), "settled": resolved demands on
    him (newest first, last 20), "silences": silences he swore, "votes": votes he is bound to,
    "favours": favours he owes}. Never a secret an NPC merely holds."""
    st = load_state(conn)
    from db import deeds
    nm = deeds.viewer_namer(conn, pid)
    done = [r for r in st["demands"].values() if r["to_cid"] == pid and r["status"] in TERMINAL
            and r.get("delivered_min")]
    done.sort(key=lambda r: (-r["created_min"], r["id"]))
    return {"open": open_demands_on(conn, pid),
            # C7 UI: the price and the deed, worded for the lord
            "settled": [dict(r, from_name=nm(r["from_cid"]), demand_line=demand_line(conn, r, pid),
                             deed_line=deed_line(conn, pid, r["deed_id"])) for r in done[:20]],
            "silences": [dict(v, by_name=nm(v["by"]), silence_line=deed_line(conn, pid, v["silence_deed_id"]))
                         for _k, v in sorted(st["silences"].items()) if v["silenced"] == pid],
            "votes": [dict(v, by_name=nm(v["by"])) for _k, v in sorted(st["votes"].items()) if v["voter"] == pid],
            "favours": [dict(v, creditor_name=nm(v["creditor"])) for _k, v in sorted(st["favours"].items())
                        if v["debtor"] == pid]}


# ---------------------------------------------------------------- votes & favours

def bound_vote_of(conn, voter_cid: str, title_id: str, spec: dict, *, consume: bool = False) -> str | None:
    """'for' / 'against' when `voter_cid` is bound on this motion, else None."""
    try:
        from db import matters
        mkey = matters.motion_key((spec or {}).get("kind"), (spec or {}).get("args"))
    except Exception:
        return None
    st = load_state(conn)
    key = f"{voter_cid}|{title_id}|{mkey}"
    v = st["votes"].get(key)
    if not v:
        return None
    if not _alive(conn, v["by"]) or not _alive(conn, voter_cid):
        return None
    if consume:
        del st["votes"][key]
        save_state(conn, st)
    return v["side"]


def consume_votes_for_motion(conn, title_id: str, spec: dict, seated=()) -> int:
    """The motion was counted and settled: every vote bound on it is spent. -> how many."""
    try:
        from db import matters
        mkey = matters.motion_key((spec or {}).get("kind"), (spec or {}).get("args"))
    except Exception:
        return 0
    st = load_state(conn)
    gone = [k for k, v in st["votes"].items() if v["title_id"] == title_id and v["motion_key"] == mkey]
    for k in gone:
        del st["votes"][k]
    if gone:
        save_state(conn, st)
    return len(gone)


def _has_war_favour(conn, cid: str, kind: str, *, day_ord=None, state=None) -> bool:
    if not cid: return False
    st = state if isinstance(state, dict) else load_state(conn)
    wf = (st.get("war_favours") or {}).get(f"{cid}|{kind}")
    if not isinstance(wf, dict): return False
    d = int(day_ord) if (day_ord is not None and int(day_ord) > 0) else (int(_REPLAY["day"]) or _now(conn) // 1440)
    return int(wf.get("until_day") or 0) >= d

def refuses_muster(conn, cid: str, *, day_ord=None, state=None) -> bool:
    return _has_war_favour(conn, str(cid or ""), "refuse_muster", day_ord=day_ord, state=state)

def sits_out_alliance(conn, cid: str, *, day_ord=None, state=None) -> bool:
    return _has_war_favour(conn, str(cid or ""), "sit_out_alliance", day_ord=day_ord, state=state)


def redeem_favour(conn, creditor_cid: str, debtor_cid: str, *, now_min: int, title_id: str = "",
                  motion_key: str = "", motion_line: str = "", vote_side: str = "for",
                  plot_id: str = "", favour_kind: str = "", war_id: str = "",
                  fort_id: str = "", ally_tid: str = "") -> dict:
    """Cash in a favour `debtor_cid` owes `creditor_cid` (plot, vote, or war favour: refuse_muster/sit_out_alliance/open_gate)."""
    st = load_state(conn); key = f"{debtor_cid}|{creditor_cid}"
    if key not in st["favours"]: return {"ok": False, "reason": "They owe you no favour."}
    if not _alive(conn, debtor_cid) or not _alive(conn, creditor_cid): return {"ok": False, "reason": "The debt died with one of you."}
    owed, fk, today, extra = dict(st["favours"][key]), str(favour_kind or "").strip().lower(), int(now_min) // 1440, {}
    if plot_id:
        from db import plots
        p = plots.get_plot(conn, plot_id)
        if not p or p.get("state") not in plots.ACTIVE_STATES or p.get("target_id") == debtor_cid or not plots.add_member(conn, plot_id, debtor_cid, "supporter", job="", since_min=int(now_min)):
            return {"ok": False, "reason": "That plot cannot take them."}
        what = "plot"
    elif title_id and motion_key:
        m = next((x for x in _vote_motions(conn, creditor_cid, debtor_cid) if x["title_id"] == title_id and x["motion_key"] == motion_key), None)
        if not m: return {"ok": False, "reason": "That motion is not before a council they sit on."}
        motion_line, what = motion_line or m.get("line", ""), "vote"
    elif fk in ("refuse_muster", "sit_out_alliance"):
        from db import lieges
        held = [str(r[0]) for r in _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id", {"c": debtor_cid})]
        if not held:
            return {"ok": False, "reason": "They hold no title to keep from a war."}
        if fk == "refuse_muster" and not lieges.liege_of(conn, debtor_cid):
            return {"ok": False, "reason": "They owe no liege a muster."}
        extra["until_day"], what = today + WAR_FAVOUR_DAYS, fk
        if fk == "refuse_muster":
            from db import war_engine as we
            recalled = 0
            for w in we.active_wars(conn):
                if w.get("status") != "raging" or (war_id and w["id"] != war_id): continue
                for h in (we._hosts_of(conn, w["id"]) or {}).values():
                    if not h or h.get("state") == "disbanded": continue
                    ally_set = {t for ts in (we._det(h.get("detail")).get("ally_keys") or {}).values() for t in (ts or ())}
                    con = we._det(h.get("contributions"))
                    dep = [t for t in held if int(con.get(t) or 0) > 0 and t != h.get("owner_title") and t not in ally_set]
                    if dep: recalled += int(we.recall_host_titles(conn, w, h, dep, day_ord=today).get("pulled") or 0)
            extra["recalled"] = recalled
    elif fk == "open_gate":
        from db import household_roles as hr, plot_betray as pb, war_engine as we
        fid = str(fort_id or pb._court(conn, debtor_cid) or hr.fort_of(conn, debtor_cid) or "")
        siege = pb.active_siege_on_fort(conn, fid) if fid else None
        if not siege: return {"ok": False, "reason": "No siege stands before that castle."}
        if not pb._is_siege_attacker(conn, siege, creditor_cid):
            return {"ok": False, "reason": "You are not besieging that castle."}
        wrow = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail", {"id": siege["war_id"]})
        if we.gate_open_live(we._det(wrow[0] if wrow else "").get("siege") or {}):
            return {"ok": False, "reason": "The gate is already unbarred."}
        if any(p["aim"] == "open_gate" and str(pb._detail(p).get("war_id") or "") == siege["war_id"] for p in pb._betray_rows(conn, pb.ACTIVE)):
            return {"ok": False, "reason": "A gatekeeper is already in your pay."}
        if _one(conn, "MATCH (c:Character {id: $c})-[:PRISONER_OF]->(:TitleNode) RETURN c.id", {"c": debtor_cid}):
            return {"ok": False, "reason": "A prisoner cannot unbar the gate."}
        if debtor_cid == siege["defender_cid"] or not (pb._court(conn, debtor_cid) == fid or hr.fort_of(conn, debtor_cid) == fid) or not (
                pb._has_token(pb._roles(conn, debtor_cid), pb.GATE_ROLE_TOKENS) or pb._council_of(conn, debtor_cid) == siege["defender_cid"]):
            return {"ok": False, "reason": "They have no hand on that castle's gate."}
        gpid = pb.accept_gate_bribe(conn, debtor_cid, creditor_cid, fid, 0, now_min=int(now_min), in_keep=(siege["defender_cid"] == _player(conn)))
        if not gpid: return {"ok": False, "reason": "They could not unbar the gate now."}
        extra["plot_id"], what = gpid, "open_gate"
    else: return {"ok": False, "reason": "Say what you call the favour in for."}
    st = load_state(conn)           # never write a copy older than add_member's own writes
    if what == "vote":
        st["votes"][f"{debtor_cid}|{title_id}|{motion_key}"] = {
            "bm_id": owed.get("bm_id", ""), "by": creditor_cid, "voter": debtor_cid, "title_id": title_id,
            "motion_key": motion_key, "motion_line": motion_line, "side": vote_side if vote_side in ("for", "against") else "for",
            "deed_id": owed.get("deed_id", ""), "day": today}
    elif what in ("refuse_muster", "sit_out_alliance"):
        wfk = f"{debtor_cid}|{what}"
        st["war_favours"][wfk] = {"bm_id": owed.get("bm_id", ""), "by": creditor_cid, "debtor": debtor_cid, "kind": what,
                                  "war_id": str(war_id or ""), "ally_tid": str(ally_tid or ""), "deed_id": owed.get("deed_id", ""),
                                  "day": today, "until_day": max(int((st["war_favours"].get(wfk) or {}).get("until_day") or 0), extra["until_day"])}
    st["favours"].pop(key, None); save_state(conn, st); _bump_epoch(conn, creditor_cid, debtor_cid)
    return {"ok": True, "what": what, **extra}


# ------------------------------------------------------------------ the deed itself

def record_extorted(conn, rec: dict, learners=(), now_min: int | None = None, place_id: str = "") -> str | None:
    """The demand was OVERHEARD or its letter FOUND: the extortion is itself a deed
    ("extorted", crime "extortion", actor = the blackmailer, victim = the pressed). Minted once
    per demand (deterministic id); each of `learners` learns it. -> the deed id."""
    from db import deeds
    now_min = int(now_min if now_min is not None else _now(conn))
    did = f"deed_extorted_{deeds.h('extorted|' + rec['id'])}"
    # the place gives the deed its fort and county: without them a pressed case sits in no moot's docket
    place_id = place_id or _live_place(conn, rec["from_cid"]) or ""
    got = deeds.record(conn, "extorted", rec["from_cid"], victim_id=rec["to_cid"], minute=now_min,
                       crime_key="extortion", deed_id=did, place_id=place_id)
    did = got or did
    if rec.get("extorted_deed_id") != did:
        _store(conn, rec, extorted_deed_id=did)
    for c in learners or ():
        if c and c not in (rec["from_cid"],):
            deeds.learn(conn, c, did, "saw" if c != rec["to_cid"] else "told", now_min, queue=False)
    return did


# ---------------------------------------------------------------- the consequences

def _hush(conn, knower, deed_id, by, how, day):
    from db import deeds
    if not deeds.has_word_cols(conn):
        return
    conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                 "SET r.hushed_by = $by, r.hush_day = $day, r.hush_how = $how",
                 {"c": knower, "d": deed_id, "by": by, "day": int(day), "how": how})


def _toll(conn, rec, now_min, complied):
    f, t, n = rec["from_cid"], rec["to_cid"], int(rec["extort_n"])
    if complied:
        _bump(conn, "OPINION_OF", t, f, -(15 + 5 * n))
        _bump(conn, "TRUST_OF", t, f, -15)
        _stress(conn, t, 8 + 4 * n)
        if n >= 2 or _score(conn, "OPINION_OF", t, f) <= -50:
            _make_rival(conn, t, f)
    else:
        _bump(conn, "OPINION_OF", f, t, -20)
        _bump(conn, "OPINION_OF", t, f, -25)
        _make_rival(conn, t, f)
        _make_rival(conn, f, t)


def _tell_all(conn, rec: dict, now_min: int) -> dict:
    """cases C6a: the pressed soul tells all he knows of the subject. -> {"confessed": bool, "told": [deed ids]}
    (what the narration may say). A CASE -> a soul who IS the deed's doer confesses (testimony.record 'confess';
    the lord then holds it via 'confessed'); any other soul's TRUE what_saw hold goes on the file and the lord
    learns the case's deed told from him - but nothing is taught when he holds nothing (dont_know) or the lord
    disbelieves the deed. A PERSON -> the lord learns up to 3 deeds the soul holds whose cast includes that
    person (told, source = him, newest first; never *_unknown, never a deed the soul himself did, never an
    occurrence child, never one the lord already knows; a private intimacy only when the soul SAW it).
    Fail-soft."""
    from db import deeds, testimony
    f, t = rec["from_cid"], rec["to_cid"]
    out = {"confessed": False, "told": []}
    sealed = ({r[0] for r in _rows(conn, "MATCH (:Character {id: $t})-[r:KNOWS_DEED]->(d:Deed) WHERE coalesce(r.hush_how, '') = 'seal' RETURN d.id", {"t": t})}
              if deeds.has_word_cols(conn) else set())
    def _tell_one(did):
        if did in sealed:
            from db import confession as _cf_bm
            return bool(_cf_bm.try_break_seal(conn, f, t, did, int(now_min) // 1440, reason="blackmail").get("ok"))
        deeds.learn(conn, f, did, "told", minute=int(now_min), source=t)
        return True

    def _lord_disbelieves(did):
        # the lord's own belief on the deed (a disbelieved deed is not taught him again)
        try:
            wc = deeds.has_word_cols(conn)
            rows = _rows(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via"
                         + (", coalesce(r.belief, '')" if wc else ""), {"c": f, "d": did})
            return bool(rows) and deeds.belief_of(rows[0][0] or "", rows[0][1] if wc else "") == "disbelieved"
        except Exception:
            return False
    try:
        if rec.get("about_kind") == "case":
            from db import case_trail, justice_engine as je
            case = je.case_of(conn, rec.get("about_id") or "")
            if not case:
                return out
            did = case.get("deed_id") or ""
            if did and testimony._is_doer(conn, t, did):
                # pressed for a matter he did himself: a confession, never a lie in the file
                testimony.record(conn, t, case, "what_saw", {"id": "confess", "kind": "confess", "refs": {}}, ears=(f,))
                if not _lord_disbelieves(did):
                    deeds.learn(conn, f, did, "confessed", minute=int(now_min), source=t)
                    out["confessed"] = True
                    out["told"].append(did)
                return out
            held = testimony._held(conn, t, did)
            if did and did in sealed:
                if not _lord_disbelieves(did) and _tell_one(did): out["told"].append(did)
                return out
            tr = case_trail.trail_of(conn, did)
            opt = testimony._holds(conn, t, case, "what_saw", tr, held)[0]
            testimony.record(conn, t, case, "what_saw", opt, ears=(f,))
            if (opt.get("kind") != "dont_know" and held
                    and held.get("via") not in deeds.UNKNOWN_DOER_VIAS
                    and did and not _lord_disbelieves(did)):
                deeds.learn(conn, f, did, "told", minute=int(now_min), source=t)
                out["told"].append(did)
        elif rec.get("about_kind") == "person":
            pid = rec.get("about_id") or ""
            # an *_unknown hold of the lord's is no knowing: telling unmasks it
            lord_has = {d["id"] for d in deeds.known_by(conn, f, limit=None, include_disbelieved=True)
                        if d.get("via") not in deeds.UNKNOWN_DOER_VIAS}
            got = []
            for d in deeds.known_by(conn, t, limit=300):
                if d.get("via") in deeds.UNKNOWN_DOER_VIAS:
                    continue
                if d.get("part_of") or d["id"] in lord_has:
                    continue
                cast = deeds.cast_of(conn, d)
                if pid not in {c for c, _r in cast}:
                    continue
                if {c for c, r in cast if r in deeds.DOER_ROLES} & {f, t}:
                    continue        # never the lord's own deed; never the pressed soul's own
                if d.get("kind") in ("intimacy", "tenderness", "self_pleasure") and d.get("via") != "saw":
                    continue        # a private act only from one who saw it
                got.append(d)
            # the shameful / criminal before the mundane, then newest
            got.sort(key=lambda d: (-_severity(d), -int(d.get("minute") or 0), d["id"]))
            for d in got:
                if len(out["told"]) >= 3: break
                if _tell_one(d["id"]): out["told"].append(d["id"])
    except Exception as exc:
        print(f"[blackmail] tell-all skipped: {exc}")
    return out


def apply_compliance(conn, rec: dict, now_min: int, *, coins_already_moved: bool = False) -> dict:
    """The target yields: the concrete concession, then the natural toll (opinion, trust, stress,
    rivalry). KNOWS_DEED on the held deed is NEVER touched. -> {"ok": True, "status": "complied"}
    or {"ok": False, "insolvent": True} (the caller then settles it as a refusal) or
    {"ok": False, "reason": ...}."""
    from db import purse
    rec = get_demand(conn, rec["id"]) or rec
    if rec["status"] in TERMINAL:
        return {"ok": False, "reason": "That is already settled."}
    f, t, today = rec["from_cid"], rec["to_cid"], int(now_min) // 1440
    k = rec["demand_kind"]
    if k == "coin" and not coins_already_moved:
        amt = int(rec["amount"])
        have = int(purse.balance(conn, ("char", t)) or 0)
        tid = _top_tid(conn, t)
        if _liquid(conn, t) < amt:
            return {"ok": False, "insolvent": True}      # never drain the chest into a purse that still cannot pay
        if have < amt and tid:
            purse.transfer(conn, ("title", tid), ("char", t), amt - have, "blackmail_topup", partial=True)
        if int(purse.transfer(conn, ("char", t), ("char", f), amt, "blackmail") or 0) < amt:
            return {"ok": False, "insolvent": True}
    elif k == "silence":
        sid = rec["silence_deed_id"]
        st = load_state(conn)
        if t == _player(conn):
            st["silences"][f"{t}|{sid}"] = {"bm_id": rec["id"], "by": f, "silenced": t, "silence_deed_id": sid,
                                            "held_deed_id": rec["deed_id"], "day": today, "broken": False}
            save_state(conn, st)
        _hush(conn, t, sid, f, "threatened", today)
        _set_fear_floor(conn, t, f, 50)        # holds the hush against word_spread.lapse_hushes (threshold 40)
    elif k == "tell":
        _told = _tell_all(conn, rec, now_min)
    elif k == "vote":
        st = load_state(conn)
        st["votes"][f"{t}|{rec['title_id']}|{rec['motion_key']}"] = {
            "bm_id": rec["id"], "by": f, "voter": t, "title_id": rec["title_id"], "motion_key": rec["motion_key"],
            "motion_line": rec["motion_line"], "side": rec["vote_side"] or "for", "deed_id": rec["deed_id"],
            "day": today}
        save_state(conn, st)
    elif k == "favour":
        if rec.get("plot_id"):
            from db import plots
            if not plots.add_member(conn, rec["plot_id"], t, "supporter", job="", since_min=int(now_min)):
                return {"ok": False, "reason": "That plot cannot take them."}
        else:
            st = load_state(conn)
            st["favours"][f"{t}|{f}"] = {"bm_id": rec["id"], "debtor": t, "creditor": f,
                                         "deed_id": rec["deed_id"], "day": today}
            save_state(conn, st)
    _toll(conn, rec, now_min, True)
    st = load_state(conn)
    _touch_hold(st, f, t, rec["deed_id"], now_min)["complied_count"] += 1
    save_state(conn, st)
    _store(conn, rec, status="complied")
    names = (_name(conn, f), _name(conn, t))
    _memory(conn, t, f"{names[0]} held a secret over {names[1]} and was paid its price in silence ({rec['demand_kind']}).",
            6, now_min, about=f)
    _memory(conn, f, f"{names[1]} yielded to {names[0]}'s price for a secret ({rec['demand_kind']}).", 4, now_min, about=t)
    _bump_epoch(conn, f, t)
    return dict({"ok": True, "status": "complied"}, **({"told": _told} if k == "tell" else {}))


def hurt_most_of(conn, deed: dict, to_cid: str, exclude: str = "") -> list[str]:
    """The souls a deed would hurt most, worst first (living adults, never `to_cid` or `exclude`):
    the betrayed spouse and the wronged (deed_witness.wronged_of), a plot's target, the victim,
    then the target's own liege (lieges.liege_of)."""
    from db import deed_witness, plots
    out = []

    def add(c):
        if c and c not in (to_cid, exclude) and c not in out and _alive(conn, c) and not _is_minor_or_unknown(conn, c):
            out.append(c)
    for c in deed_witness.wronged_of(conn, deed, [to_cid]):
        add(c)
    if (deed.get("kind") or "") in _PLOT_KINDS and deed.get("ref_id"):
        p = plots.get_plot(conn, deed["ref_id"])
        add((p or {}).get("target_id"))
    add(deed.get("victim_id"))
    if not deed.get("victim_id"):
        from db import deeds as _dd_hm
        add(next((c for c, r in _dd_hm.cast_of(conn, deed) if r == "victim"), ""))
    try:
        from db import lieges
        add(lieges.liege_of(conn, to_cid))
    except Exception:
        pass
    return out


def _residents_at(conn, place):
    """Living souls anchored at a place, its structures or their rooms (three plain hops)."""
    if not place:
        return []
    seen = []
    for q in ("MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $p}) WHERE coalesce(c.is_dead, false) = false RETURN c.id",
              "MATCH (:LocationNode {id: $p})-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
              "WHERE coalesce(c.is_dead, false) = false RETURN c.id",
              "MATCH (:LocationNode {id: $p})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
              "WHERE coalesce(c.is_dead, false) = false RETURN c.id"):
        for r in _rows(conn, q + " ORDER BY c.id", {"p": place}):
            if r[0] not in seen:
                seen.append(r[0])
    return sorted(seen)


def send_exposure_letter(conn, from_cid, hurt_cid, deed_id, now_min, *, bm_id="", press_against="") -> str | None:
    """The blackmailer writes the deed to someone who is not here: a signed instrument letter
    carrying `deed_ids`, so the reader learns it only when the courier arrives (post_engine
    _made_known_to). A letter to the PLAYER goes by the word door instead (model-written).
    With press_against, the reader (a county lord) presses the case on arrival (on_letter).
    Tagged blackmail_reply/blackmail_exposure so post_engine's blackmail hook reaches on_letter."""
    from db import deeds, post_engine
    if deeds.via_of(conn, from_cid, deed_id) in deeds.UNKNOWN_DOER_VIAS:
        return None
    if hurt_cid == _player(conn):
        from db import word
        deed = deeds.get(conn, deed_id) or {}
        return word.send_word(conn, facts=[f"{deed_witness_plain(conn, deed)}."], subjects=[from_cid],
                              origin_id=_live_place(conn, from_cid) or "", scope="auto", kind="deed_report",
                              sender=from_cid, at_minute=int(now_min), deed_id=deed_id)
    deed = deeds.get(conn, deed_id) or {}
    lid = post_engine.create_letter(conn, from_cid, hurt_cid, f"{deed_witness_plain(conn, deed)}.",
                                    intent="news", signed=True, origin="instrument")
    if not lid:
        return None
    lt = post_engine.load_letter(conn, lid)
    lt.update({"deed_ids": [deed_id], "blackmail_exposure": deed_id, "blackmail_reply": bm_id or "bm_exposure",
               "blackmail_against": press_against or ""})
    if _REPLAY["day"] and int(lt.get("sent_minute") or 0) > int(now_min):
        lt["sent_minute"] = int(now_min)
    post_engine.save_letter(conn, lt)
    return lid


def deed_witness_plain(conn, deed):
    try:
        from db import deed_witness, deeds, plots
        # FIX-A: the doers as the deed stands for those who hold it (cast_of: a tale's
        # alleged), or a tale exposed reads "someone ..." and tells the reader it is one
        cast = deeds.cast_of(conn, deed) if deed else []
        if (deed or {}).get("kind") in deed_witness._PLOT_SECRET_KINDS:
            doers = plots.exposed_doers_of_deed(conn, deed, cast)
        else:
            actors = [c for c, r in cast if r == "actor"]
            doers = actors + [c for c, r in cast
                              if r in ("partner", "turner", "plotter") and c not in actors]
        return deed_witness.plain(conn, deed, doers=doers)
    except Exception:
        return "a wrong was done"


def apply_refusal(conn, rec: dict, now_min: int) -> dict:
    """The target defies: the bitterness, then the EXPOSURE at the speed of word. (1) a crime is
    pressed where the blackmailer can press it, else reported to the county lord by word/letter;
    (2) it is told to the one it hurts most (spoken if he is here, by word if the lord, else a
    letter); (3) up to WORD_EXPOSE_SEEDS souls here learn it and word_spread carries it on.
    No cap on repeat demands. -> {"ok", "status": "refused", "exposed": [cids], "pressed": case|None}."""
    rec = get_demand(conn, rec["id"]) or rec
    if rec["status"] in TERMINAL:
        return {"ok": False, "reason": "That is already settled."}
    f, t, did = rec["from_cid"], rec["to_cid"], rec["deed_id"]
    _toll(conn, rec, now_min, False)
    st = load_state(conn)
    _touch_hold(st, f, t, did, now_min)["refused_count"] += 1
    save_state(conn, st)
    _store(conn, rec, status="refused")
    out = _expose(conn, rec, now_min)
    _memory(conn, f, f"{_name(conn, t)} defied {_name(conn, f)}'s price for a secret, and it was let out.", 5, now_min, about=t)
    _bump_epoch(conn, f, t)
    return dict(out, ok=True, status="refused")


def _expose(conn, rec, now_min):
    """The exposure cascade (see apply_refusal). -> {"exposed": [...], "pressed": case|None}."""
    from db import deeds, tolls, word
    f, t, did = rec["from_cid"], rec["to_cid"], rec["deed_id"]
    if deeds.via_of(conn, f, did) in deeds.UNKNOWN_DOER_VIAS:
        return {"exposed": [], "pressed": None}
    pid = _player(conn)
    deed = deeds.get(conn, did) or {}
    here = _live_place(conn, f)
    exposed, case = [], None
    if _alive(conn, f) and not _captive(conn, f):
        # (1) a crime goes to its court
        if deed.get("crime_key"):
            lord, _n = tolls.county_lord(conn, deed.get("county_id") or "")
            own = False
            if f == pid:
                from db import deed_witness
                own = bool(deed.get("county_id") and deed.get("county_id") == deed_witness.player_county(conn))
                if own:
                    case = deeds.press(conn, f, did, int(now_min), against=t)
            if not own and lord and lord not in (t, f):      # outside his own county the player's report goes to that lord
                if lord == pid:
                    word.send_word(conn, facts=[f"{deed_witness_plain(conn, deed)}."], subjects=[f, t],
                                   origin_id=here or "", scope="auto", kind="deed_report", sender=f,
                                   at_minute=int(now_min), deed_id=did)
                elif _live_place(conn, lord) == here:
                    deeds.learn(conn, lord, did, "told", int(now_min), queue=False, source=f)
                    case = deeds.press(conn, f, did, int(now_min), against=t)
                else:
                    send_exposure_letter(conn, f, lord, did, now_min, bm_id=rec["id"], press_against=t)
        # (2) the one it hurts most
        hurt = hurt_most_of(conn, deed, t, exclude=f)
        if hurt:
            h = hurt[0]
            if h == pid:
                word.send_word(conn, facts=[f"{deed_witness_plain(conn, deed)}."], subjects=[f, t],
                               origin_id=here or "", scope=word.HERE if word.lord_place(conn, pid) == here else "auto",
                               kind="deed_report", sender=f, at_minute=int(now_min), deed_id=did)
                exposed.append(h)
            elif _live_place(conn, h) == here:
                deeds.learn(conn, h, did, "told", int(now_min), queue=False, source=f)
                if (deed.get("kind") or "") in _PLOT_KINDS:
                    deeds._record_plot_informed(conn, deed, f, h, minute=int(now_min), teach_recipient=True)
                exposed.append(h)
            elif send_exposure_letter(conn, f, h, did, now_min, bm_id=rec["id"]):
                exposed.append(h)
        # (3) spread by the word, where the blackmailer stands
        doers = {c for c, r in deeds.cast_of(conn, deed)
                 if r in ("actor", "partner", "turner", "plotter")} | {t}
        n = 0
        for c in _residents_at(conn, here):
            if n >= WORD_EXPOSE_SEEDS:
                break
            if c in (f, pid) or c in doers or _is_minor_or_unknown(conn, c):
                continue
            if deeds.learn(conn, c, did, "told", int(now_min), queue=False, source=f):
                n += 1
                exposed.append(c)
    return {"exposed": exposed, "pressed": case}


def _captive(conn, cid):
    try:
        from db import dungeon
        return bool(dungeon.held(conn, cid))
    except Exception:
        return False


# ------------------------------------------------------------------ settling a demand

def settle_response(conn, bm_id: str, choice: str, now_min: int, note: str = "") -> dict:
    """The single door for 'comply' | 'refuse'. -> {"ok", "status", "reply_letter_id", "narration"}
    or {"ok": False, "reason"}. In person (or an arrived letter) it lands at once; a LETTER demand
    answered from afar goes 'reply_in_flight' and lands when the reply reaches the blackmailer
    (on_letter): no coin, pledge, vote or exposure before the courier. An NPC target's silence
    is kept at once on his own side. `note`: the lord's own words when he answered by
    letter from the Matters window (db/matter_post.py) - they ride beneath his seal on the
    reply letter (no letter, no line)."""
    rec = get_demand(conn, bm_id)
    if not rec:
        return {"ok": False, "reason": "There is no such demand."}
    if choice not in ("comply", "refuse"):
        return {"ok": False, "reason": "Comply or refuse."}
    if rec["status"] != "open":
        return {"ok": False, "reason": "That demand is not open to answer."}
    if choice == "comply":
        ok, why = can_comply(conn, rec)
        if not ok:
            return {"ok": False, "reason": why}
    pid = _player(conn)
    if rec["via"] == "letter":
        if choice == "comply" and rec["demand_kind"] == "silence" and rec["to_cid"] != pid:
            _hush(conn, rec["to_cid"], rec["silence_deed_id"], rec["from_cid"], "threatened", int(now_min) // 1440)
        rec = _store(conn, rec, status="reply_in_flight", reply_choice=choice,
                     due_day=max(int(rec["due_day"]), int(now_min) // 1440 + REPLY_GRACE_DAYS))
        lid = send_reply_letter(conn, rec, choice, now_min, note=note)
        if lid:
            _bump_epoch(conn, rec["from_cid"], rec["to_cid"])
            return {"ok": True, "status": "reply_in_flight", "reply_letter_id": lid,
                    "narration": narrate_reply(conn, rec, choice, rec["to_cid"])}
        print("[blackmail] reply letter could not be sealed: settling at once")
        rec = _store(conn, rec, status="open", reply_choice="")
    return _land(conn, rec, choice, now_min)


def _land(conn, rec, choice, now_min):
    if choice == "comply":
        res = apply_compliance(conn, rec, now_min)
        if not res.get("ok"):
            if res.get("insolvent"):
                rec = _store(conn, rec, reply_choice="refuse")      # the paid word was not kept: the letter reads as a refusal
                res = apply_refusal(conn, rec, now_min)
            else:
                return dict(res, narration="")
    else:
        res = apply_refusal(conn, rec, now_min)
    rec = get_demand(conn, rec["id"]) or rec
    return {"ok": True, "status": rec["status"], "reply_letter_id": rec.get("reply_letter_id", ""),
            "narration": narrate_reply(conn, rec, "comply" if rec["status"] == "complied" else "refuse", rec["to_cid"])}


# ---------------------------------------------------------------------- the letters

def _tag_letter(conn, lid, **keys):
    from db import post_engine
    lt = post_engine.load_letter(conn, lid)
    if lt is None:
        return None
    lt.update(keys)
    post_engine.save_letter(conn, lt)
    return lt


def _stamp_sent(conn, lid, now_min):
    """A letter minted while daily_pass replays an earlier day carries that day's minute."""
    if not _REPLAY["day"]:
        return
    from db import post_engine
    lt = post_engine.load_letter(conn, lid)
    if lt is not None and int(lt.get("sent_minute") or 0) > int(now_min):
        lt["sent_minute"] = int(now_min)
        post_engine.save_letter(conn, lt)


def _queue_cover(conn, lid, rec, kind, sender, recipient):
    try:
        from db import instrument_cover
        instrument_cover.queue(conn, lid, {"id": rec["id"], "kind": kind, "from_cid": sender, "to_cid": recipient,
                                           "demand_kind": rec["demand_kind"]}, "")
    except Exception as exc:
        print(f"[blackmail] cover not queued: {exc}")


def send_demand_letter(conn, rec: dict, now_min: int) -> str | None:
    """Seal the demand as a SIGNED instrument letter (post_engine.create_letter origin
    'instrument', body = narrate_demand terms), tagged blackmail_demand / blackmail_deed_id. When
    the addressee is the player a model-written covering line is asked for
    (instrument_cover, kind 'blackmail_demand'). -> the letter id or None (nothing sealed; the
    daily pass tries again)."""
    from db import post_engine
    # The body is frozen at sealing in the READER's knowledge with the SIGNER named
    # (_signed_namer): it called the signer 'a noble gentleman' in his own letter, above his own
    # signature (user 11-03). The writer's knowledge would leak third parties (Argon 11-03).
    lid = post_engine.create_letter(conn, rec["from_cid"], rec["to_cid"], narrate_demand(conn, rec, rec["to_cid"]),
                                    intent="demand", signed=True, origin="instrument")
    if not lid:
        return None
    _tag_letter(conn, lid, blackmail_demand=rec["id"], blackmail_deed_id=rec["deed_id"])
    _stamp_sent(conn, lid, now_min)
    _store(conn, rec, letter_id=lid)
    if rec["to_cid"] == _player(conn):
        _queue_cover(conn, lid, rec, "blackmail_demand", rec["from_cid"], rec["to_cid"])
    return lid


def send_reply_letter(conn, rec: dict, choice: str, now_min: int, note: str = "") -> str | None:
    """The answer rides back: a signed instrument letter from the pressed to the blackmailer
    (never post_engine.create_reply, which is capped and would strand the demand), tagged
    blackmail_reply. The original letter is marked replied. `note`: the answerer's own words,
    set beneath the seal (diplomacy.answer's form)."""
    from db import post_engine
    # Rendered for the blackmailer (the reader) with the answerer - who signs it - named: it
    # fogged the lord's own name in his own reply ('a noble gentleman refuses...', user 11-03).
    # The demand came signed, so the answerer knows whose demand he answers.
    try:
        from db import name_knowledge
        name_knowledge.ensure_knows_name(conn, rec["to_cid"], rec["from_cid"], "letter", now_min)
    except Exception as exc:
        print(f"[blackmail] reply: signer's name not taught: {exc}")
    body = narrate_reply(conn, rec, choice, rec["from_cid"])
    note = " ".join(str(note or "").split())
    if note:
        body = f"{str(body or '').rstrip()}\n\nBeneath the seal, in the writer's own hand: “{note}”"
    lid = post_engine.create_letter(conn, rec["to_cid"], rec["from_cid"], body,
                                    intent="reply", signed=True, origin="instrument", reply_to=rec.get("letter_id", ""))
    if not lid:
        return None
    _tag_letter(conn, lid, blackmail_reply=rec["id"], blackmail_choice=choice)
    _stamp_sent(conn, lid, now_min)
    _store(conn, rec, reply_letter_id=lid)
    orig = post_engine.load_letter(conn, rec["letter_id"]) if rec.get("letter_id") else None
    if orig:
        post_engine.set_state(conn, orig, "replied", read_minute=orig.get("read_minute") or int(now_min))
    if rec["from_cid"] == _player(conn):
        _queue_cover(conn, lid, rec, "blackmail_reply", rec["to_cid"], rec["from_cid"])
    return lid


def on_letter(conn, letter: dict, cid: str, now_min: int) -> dict | None:
    """A blackmail letter reached / was opened by `cid`. Returns {"event": ...} or None.
      * returned undelivered -> the demand lapses;
      * a third party (neither sender nor addressee): learns the held deed (via 'letter') and the
        extortion is itself a deed (record_extorted);
      * the demand reaches its addressee: 'in_flight' -> 'open' (the player's docket shows it only
        now); an NPC addressee answers by the keyed rule at once and the reply rides back;
      * the reply reaches the blackmailer: comply -> apply_compliance (the coin / pledge / vote
        lands NOW; a payer who spent down while the courier rode is a refusal), refuse ->
        apply_refusal;
      * an exposure letter reaching its reader: he learns the deed (post_engine does) and, if the
        letter asks it, presses the case against the doer."""
    from db import deeds
    bid = letter.get("blackmail_demand") or letter.get("blackmail_reply")
    if not bid or not cid:
        return None
    now_min = int(now_min)
    if letter.get("blackmail_exposure"):
        if cid == letter.get("recipient_cid") and letter.get("blackmail_against") and cid != _player(conn) \
                and not letter.get("returned"):
            # the BLACKMAILER is the accuser and the source: the lord who reads it judges, he does not accuse
            _guard("learn on arrival", deeds.learn, conn, cid, letter["blackmail_exposure"], "letter", now_min,
                   queue=False, source=letter.get("sender_cid") or "")
            _guard("press on arrival", deeds.press, conn, letter.get("sender_cid") or cid,
                   letter["blackmail_exposure"], now_min, against=letter["blackmail_against"])
            if ((deeds.get(conn, letter["blackmail_exposure"]) or {}).get("kind") or "") in _PLOT_KINDS:
                _guard("plot informed", deeds._record_plot_informed, conn,
                       deeds.get(conn, letter["blackmail_exposure"]) or {}, letter.get("sender_cid") or "", cid,
                       minute=now_min, via="letter", teach_recipient=True)
        return {"event": "exposure_read"}
    rec = get_demand(conn, bid)
    if not rec:
        return None
    if letter.get("returned"):
        if rec["status"] in UNRESOLVED:
            _store(conn, rec, status="lapsed")
        return {"event": "lapsed"}
    sender, recipient = letter.get("sender_cid"), letter.get("recipient_cid")
    if cid not in (sender, recipient):
        did = letter.get("blackmail_deed_id") or rec["deed_id"]
        deeds.learn(conn, cid, did, "letter", now_min, queue=False)
        record_extorted(conn, rec, learners=[cid], now_min=now_min)
        return {"event": "snooped"}
    if letter.get("blackmail_demand") and cid == recipient and cid != sender:
        if rec["status"] != "in_flight":
            return {"event": "stale"}
        rec = _open_it(conn, rec, now_min)
        _bump_epoch(conn, rec["from_cid"], rec["to_cid"])
        if cid != _player(conn):
            letter["state"], letter["read_minute"] = "read", now_min
            from db import post_engine
            post_engine.save_letter(conn, letter)
            choice = npc_decide_response(conn, rec)
            settle_response(conn, rec["id"], choice, now_min)
        return {"event": "opened"}
    if letter.get("blackmail_reply") and cid == recipient and cid == rec["from_cid"]:
        if rec["status"] != "reply_in_flight":
            return {"event": "stale"}
        choice = rec.get("reply_choice") or letter.get("blackmail_choice") or "refuse"
        _land(conn, rec, choice, now_min)
        if cid != _player(conn):
            letter["state"], letter["read_minute"] = "read", now_min
            from db import post_engine
            post_engine.save_letter(conn, letter)
        return {"event": "answered", "choice": choice}
    return None


def on_letter_purloined(conn, letter: dict, now_min: int) -> None:
    """A blackmail letter was stolen off the furniture: it will never arrive. The demand does not
    hang: a demand letter lapses; a lost reply is read by the blackmailer as silence (daily_pass
    settles it as a refusal once its due day passes). The thief reads it later via on_letter."""
    bid = letter.get("blackmail_demand") or letter.get("blackmail_reply")
    rec = get_demand(conn, bid) if bid else None
    if not rec:
        return
    if letter.get("blackmail_demand") and rec["status"] == "in_flight":
        _store(conn, rec, status="lapsed")


# ------------------------------------------------------------------ silence & succession

def on_silence_broken(conn, teller_cid: str, told_deed_id: str, now_min: int) -> dict | None:
    """`teller_cid` said (told, accused, wrote) a deed he swore silence on. Mints ONE
    broken_confidence (deterministic id, shared with word_spread.on_told_by), teaches it to
    `by` only if he is here (else word must carry it: daily_pass retaliates once `by` KNOWS it).
    -> the silence entry or None."""
    from db import deeds
    st = load_state(conn)
    key = f"{teller_cid}|{told_deed_id}"
    ent = st["silences"].get(key)
    if not ent or ent.get("broken"):
        return None
    ent["broken"] = True
    bc = f"deed_broken_confidence_{deeds.h(f'broken_confidence|{teller_cid}|{told_deed_id}')}"
    ent["bc_deed_id"] = bc
    save_state(conn, st)
    _hush(conn, teller_cid, told_deed_id, "", "lapsed:threatened", int(now_min) // 1440)
    deeds.record(conn, "broken_confidence", teller_cid, victim_id=ent["by"], ref_id=told_deed_id,
                 minute=int(now_min), crime_key="", deed_id=bc)
    if _live_place(conn, ent["by"]) == _live_place(conn, teller_cid):
        deeds.learn(conn, ent["by"], bc, "told", int(now_min), queue=False, source=teller_cid)
    return ent


def on_character_death(conn, dead_cid: str) -> None:
    """Demands with the dead lapse; his holds, bound votes, silences and favours die with him
    (a dead blackmailer's threats and a dead debtor's debts). Wired from heir_session
    ._drop_blackmail (the player's death) and callable from death_engine for an NPC's."""
    if not dead_cid:
        return
    st = load_state(conn)
    for r in st["demands"].values():
        if dead_cid in (r["from_cid"], r["to_cid"]) and r["status"] in UNRESOLVED:
            r["status"] = "lapsed"
    st["holds"] = {k: v for k, v in st["holds"].items() if dead_cid not in (v["knower"], v["target"])}
    st["votes"] = {k: v for k, v in st["votes"].items() if dead_cid not in (v["by"], v["voter"])}
    st["silences"] = {k: v for k, v in st["silences"].items() if dead_cid not in (v["by"], v["silenced"])}
    st["favours"] = {k: v for k, v in st["favours"].items() if dead_cid not in (v["debtor"], v["creditor"])}
    st["war_favours"] = {k: v for k, v in st["war_favours"].items() if dead_cid not in (v.get("debtor"), v.get("by"))}
    save_state(conn, st)
    _bump_epoch(conn, dead_cid)


# --------------------------------------------------------------- the keyed NPC rules

def _roll(key, mod):
    return zlib.crc32(key.encode()) % mod


def npc_decide_demand(conn, knower_cid: str, target_cid: str, deed: dict, opts: dict | None, day_ord: int,
                      *, st: dict | None = None, ctx: dict | None = None) -> dict | None:
    """The off-screen rule (and the no-model fallback): -> {"demand_kind", **kwargs for open_demand}
    or None (hold). `deed` is a blackmailable_deeds row; `opts` is demand_options (or None to
    compute only what the score gate and winning branch actually need)."""
    tr = _traits(conn, knower_cid)
    op = _score(conn, "OPINION_OF", knower_cid, target_cid)
    if tr & {"Honest", "Just", "Compassionate"} and op > -20:
        return None
    st = load_state(conn) if st is None else st
    hold = st["holds"].get(_hold_key(knower_cid, target_cid, deed["deed_id"])) or {}
    from db import plots, purse
    score = 0
    if tr & {"Deceitful", "Schemer", "Greedy", "Ambitious"}:
        score += 25
    active_plots = plots.plots_of(conn, knower_cid, active_only=True)
    led = [p for p in active_plots if p.get("leader_id") == knower_cid]
    if led:
        score += 20
    if int(purse.balance(conn, ("char", knower_cid)) or 0) < 15:
        score += 15
    score -= max(0, op // 2) + max(0, _score(conn, "FEAR_OF", knower_cid, target_cid) // 2)
    done = int(hold.get("complied_count", 0))
    if done:
        since = int(day_ord) - int(hold.get("last_demand_day", 0))
        score += -45 + (15 if "Greedy" in tr else 0) + max(0, since - 30)
    score += _roll(f"bm_ask|{knower_cid}|{target_cid}|{deed['deed_id']}|{day_ord}", 21) - 10
    if score < 0:
        return None
    if opts is not None:
        sil = opts["silence"]["deeds"] if opts["silence"]["enabled"] else []
    else:
        sil = _silence_candidates(conn, knower_cid, target_cid, include_prose=False,
                                  cast_cache=ctx["cast"] if ctx is not None else None,
                                  mine_plots=active_plots, first_only=True)
    if sil:
        score += 20
    if score < 20:
        return None
    if sil:
        return {"demand_kind": "silence", "silence_deed_id": sil[0]["deed_id"]}
    if led:
        if opts is not None:
            jp = [o["plot_id"] for o in opts["favour"]["options"] if o["subtype"] == "join_plot"]
        else:
            theirs = {p["id"] for p in plots.plots_of(conn, target_cid, active_only=False)}
            jp = [p["id"] for p in active_plots
                  if p["id"] not in theirs and p.get("target_id") != target_cid
                  and not (p.get("aim") == "feud" and int(p.get("secrecy") or 0) <= 0)]
        if jp:
            mine = {p["id"] for p in led}
            jp = [pid for pid in jp if pid in mine] or jp
            return {"demand_kind": "favour", "plot_id": jp[0]}
    motions = (opts["vote"]["motions"] if opts["vote"]["enabled"] else []) if opts is not None else _vote_motions(conn, knower_cid, target_cid)
    if motions:
        m = motions[0]
        return {"demand_kind": "vote", "title_id": m["title_id"], "motion_key": m["motion_key"],
                "motion_line": m["line"], "vote_side": "for"}
    if opts is not None:
        amt = opts["coin"]["recommended"]
    else:
        n = int(hold.get("complied_count", 0)) + int(hold.get("refused_count", 0)) + 1
        d_obj = ((ctx.get("secret") or {}).get(deed["deed_id"]) if ctx is not None else None) or deed["deed_id"]
        amt = coin_ask_for(conn, knower_cid, target_cid, d_obj, n)
    return {"demand_kind": "coin", "amount": amt}


def npc_decide_response(conn, bm_id_or_rec) -> str:
    """The off-screen target's keyed answer: 'comply' | 'refuse'. Dread of exposure + fear of the
    blackmailer (+ cowardice) against pride, rank, kinship to a plot's target, the weariness of
    paying before and the pain of this price."""
    from db import deeds
    rec = bm_id_or_rec if isinstance(bm_id_or_rec, dict) else get_demand(conn, bm_id_or_rec)
    if not rec or not can_comply(conn, rec)[0]:
        return "refuse"
    f, t = rec["from_cid"], rec["to_cid"]
    deed = deeds.get(conn, rec["deed_id"]) or {}
    tr = _traits(conn, t)
    # User's rule (WP-TRUTH): a pressed soul answers from her OWN knowledge.
    # If she truly did it (INVOLVED_IN doer), standard guilt dread applies; if
    # it is a false tale about her, she knows it is false and weighs fear of
    # the town/court believing it + FEAR_OF(t, f) against innocence resistance.
    is_true_doer = any(c == t and r in ("actor", "partner", "turner")
                       for c, r in deeds.involved(conn, rec["deed_id"]))
    if is_true_doer:
        dread = {3: 45, 2: 30, 1: 15}[_severity(deed)] + _score(conn, "FEAR_OF", t, f) // 3 + (20 if "Craven" in tr else 0)
        resist = 25 if tr & {"Brave", "Wrathful", "Arrogant"} else 0
    else:
        st_f, st_t = _station(conn, f), _station(conn, t)
        station_fear = 16 if (st_f == "ruler" and st_t != "ruler") else (
            10 if (st_f == "noble" and st_t == "commoner") else 0)
        wc = deeds.has_word_cols(conn)
        bel_n = 0
        for cid_k, via_k, raw_b in _rows(
                conn,
                "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                "WHERE coalesce(c.is_dead, false) = false "
                + ("RETURN c.id, coalesce(r.via, ''), coalesce(r.belief, '')"
                   if wc else "RETURN c.id, coalesce(r.via, ''), ''"),
                {"d": rec["deed_id"]}):
            if cid_k in (f, t) or (via_k or "") in deeds.UNKNOWN_DOER_VIAS:
                continue
            bel_k = deeds.belief_of(via_k or "", raw_b or "") if wc else "believed"
            if bel_k in ("believed", "certain"):
                bel_n += 1
        town_fear = {3: 24, 2: 14, 1: 6}[_severity(deed)] + station_fear + min(15, bel_n * 5)
        dread = town_fear + _score(conn, "FEAR_OF", t, f) // 2 + (20 if "Craven" in tr else 0)
        resist = 25 + (25 if tr & {"Brave", "Wrathful", "Arrogant"} else 0) + (
            10 if tr & {"Honest", "Just"} else 0)
    if _station(conn, t) == "ruler" and _station(conn, f) == "commoner" and not deed.get("crime_key"):
        resist += 20
    if rec["demand_kind"] == "favour" and rec.get("plot_id"):
        from db import plots
        tgt = (plots.get_plot(conn, rec["plot_id"]) or {}).get("target_id") or ""
        if tgt and (_score(conn, "OPINION_OF", t, tgt) >= 40 or deeds._kin(conn, t, tgt)):
            resist += 25
    if rec["demand_kind"] == "tell":
        # a tell is a confession for the soul who DID the matter (by its severity), and a betrayal
        # of one he loves or is kin to
        try:
            _tc = None
            if rec.get("about_kind") == "case":
                from db import justice_engine as _je_nr, testimony as _ty_nr
                _tc = _je_nr.case_of(conn, rec.get("about_id") or "")
                _td = (_tc or {}).get("deed_id") or ""
                if _td and _ty_nr._is_doer(conn, t, _td):
                    resist += {3: 55, 2: 35, 1: 20}[_severity(deeds.get(conn, _td) or {})]
            _tg = (rec.get("about_id") if rec.get("about_kind") == "person"
                   else ((_tc or {}).get("accused_id") or ""))
            if _tg and _tg != t and (_score(conn, "OPINION_OF", t, _tg) >= 40 or deeds._kin(conn, t, _tg)):
                resist += 25
        except Exception as _tx:
            print(f"[blackmail] tell resistance skipped: {_tx}")
    st = load_state(conn)
    resist += 18 * int((st["holds"].get(_hold_key(f, t, rec["deed_id"])) or {}).get("complied_count", 0))
    if rec["demand_kind"] == "coin":
        resist += int(30 * int(rec["amount"]) / max(1, _liquid(conn, t)))
    net = dread - resist + _roll(f"bm_ans|{rec['id']}", 17) - 8
    return "comply" if net >= 15 else "refuse"


# ------------------------------------------------------------------------ daily pass

def _settle_overdue(conn, rec, today, now_min):
    f = rec["from_cid"]
    if _captive(conn, f):
        return          # a gaoled blackmailer cannot carry out his threat; it waits on his freedom
    if rec["status"] == "open":
        if rec["to_cid"] == _player(conn) or rec["via"] == "in_person":
            apply_refusal(conn, rec, now_min)
        else:
            _land(conn, rec, npc_decide_response(conn, rec), now_min)
    elif rec["status"] == "reply_in_flight":
        # the reply never came (lost on the road): silence reads as refusal
        apply_refusal(conn, rec, now_min)
    elif rec["status"] == "in_flight":
        _store(conn, rec, status="lapsed")


def daily_pass(conn, day_ord: int, events_out: list | None = None) -> None:
    """One game day of blackmail. Cursor-guarded; its clock is day_ord * 1440 + 480 (never the
    live clock) and every roll is keyed, so seven single days equal one seven-day jump.
    A: lapse the dead, reset stale walk-ups, retry unsealed letters, purge spent votes, settle
       overdue demands, retaliate on a broken silence once the blackmailer KNOWS it.
    B: ONE bounded scan of KNOWS_DEED x INVOLVED_IN: NPC holders (never the player) decide to
       press: the keep's souls are handed to the model (reaction_lane 'blackmail_ask', at most
       MAX_KEEP_ASKS_PER_DAY a day) and the rest by the keyed rule (at most
       MAX_WORLD_DEMANDS_PER_DAY a day, landed rulers and plot leaders first)."""
    ensure_schema(conn)
    st = load_state(conn)
    day_ord = int(day_ord)
    cursor = int(st["cursor_day"] or 0)
    if cursor >= day_ord:
        return
    if cursor == 0 or day_ord - cursor > CATCHUP_MAX_DAYS:
        cursor = day_ord - 1 if cursor == 0 else day_ord - CATCHUP_MAX_DAYS
    pid = _player(conn)
    try:
        # every missed day is replayed from its own cursor, so seven single days equal one seven-day jump
        for today in range(cursor + 1, day_ord + 1):
            _REPLAY["day"] = today
            now_min = today * 1440 + 480
            ok = False
            try:
                st = _step_a(conn, st, today, now_min) or load_state(conn)
                st = _step_favours(conn, today, now_min, st=st, pid=pid)
                st = _step_b(conn, today, now_min, events_out, st=st, pid=pid)
                ok = True
            finally:
                if not ok:
                    st = load_state(conn)
                st["cursor_day"] = today
                save_state(conn, st)
    finally:
        _REPLAY["day"] = 0


FAVOUR_CALL_PCT = 25            # an NPC creditor's daily chance of calling a favour in when he has a use for it


def _step_favours(conn, today, now_min, st=None, pid=None):
    """An NPC creditor calls an owed favour in (ruling c7.2 A, NPC parity with the player's door):
    for the plot he leads, else a motion before his council. Keyed, so replay-equivalent;
    redeem_favour spends the favour and charges no second toll."""
    if st is None:
        st = load_state(conn)
    if not st["favours"]:
        return st
    if pid is None:
        pid = _player(conn)
    mutated = False
    for key in sorted(st["favours"]):
        fv = st["favours"].get(key) or {}
        cred, debt = fv.get("creditor"), fv.get("debtor")
        if not cred or not debt or cred == pid or _roll(f"bm_favour|{key}|{today}", 100) >= FAVOUR_CALL_PCT:
            continue
        if not _alive(conn, cred) or not _alive(conn, debt) or _captive(conn, cred):
            continue
        try:
            from db import plots
            in_now = {p["id"] for p in plots.plots_of(conn, debt, active_only=False)}
            for p in plots.plots_of(conn, cred, active_only=True):
                if p.get("leader_id") == cred and p["id"] not in in_now and p.get("target_id") != debt:
                    if redeem_favour(conn, cred, debt, now_min=now_min, plot_id=p["id"]).get("ok"):
                        mutated = True
                        break
            else:
                m = next(iter(_vote_motions(conn, cred, debt)), None)
                if m and redeem_favour(conn, cred, debt, now_min=now_min, title_id=m["title_id"],
                                       motion_key=m["motion_key"], motion_line=m.get("line", ""),
                                       vote_side="for").get("ok"):
                    mutated = True
        except Exception as exc:
            print(f"[blackmail] favour call skipped: {exc}")
    return load_state(conn) if mutated else st


def _step_a(conn, st, today, now_min):
    from db import deeds, matters, post_engine
    mutated = False
    for bid in sorted(st["demands"]):
        r = st["demands"][bid]
        if not r or r["status"] not in UNRESOLVED:
            continue
        if mutated:
            r = get_demand(conn, bid)
            if not r or r["status"] not in UNRESOLVED:
                continue
        mutated = True
        if not _alive(conn, r["from_cid"]) or not _alive(conn, r["to_cid"]):
            _store(conn, r, status="lapsed")
            continue
        if r["status"] == "approaching":
            if now_min - int(r["created_min"]) > APPROACH_STALE_MIN:
                _store(conn, r, status="lapsed")
            continue
        if r["status"] == "in_flight":
            if not r.get("letter_id") and r["via"] == "letter":
                if r["from_cid"] != _player(conn):
                    send_demand_letter(conn, r, now_min)
                continue
            lt = post_engine.load_letter(conn, r["letter_id"]) if r.get("letter_id") else None
            if lt is None or lt.get("state") in ("purloined",):
                _store(conn, r, status="lapsed")
            elif lt.get("state") in ("delivered_room", "delivered_hand", "read", "replied") \
                    and r["to_cid"] != _player(conn):
                on_letter(conn, lt, r["to_cid"], now_min)     # arrived while no hook ran
            continue
        if r["status"] == "reply_in_flight":
            lt = post_engine.load_letter(conn, r["reply_letter_id"]) if r.get("reply_letter_id") else None
            if lt and lt.get("state") in ("delivered_room", "delivered_hand", "read", "replied") \
                    and r["from_cid"] != _player(conn):
                on_letter(conn, lt, r["from_cid"], now_min)
                continue
            if lt and lt.get("state") in ("delivered_room", "delivered_hand") and r["from_cid"] == _player(conn):
                # the answer is on the lord's desk, unread: it was given in time, so the deadline cannot
                # turn it into a refusal by silence - it lands when he reads it
                continue
        if int(r["due_day"]) and today > int(r["due_day"]):
            _settle_overdue(conn, r, today, now_min)
    # bound votes whose motion left the agenda are stale
    if mutated:
        st = load_state(conn)
    dirty = False
    for key, v in sorted(st["votes"].items()):
        try:
            keys = {matters.motion_key(i.get("kind"), i.get("args")) for i in matters.agenda(conn, v["title_id"])}
        except Exception:
            continue
        if v["motion_key"] not in keys and today - int(v.get("day") or 0) > 1:
            del st["votes"][key]
            dirty = True
    # a broken silence is answered once the blackmailer KNOWS the broken confidence
    due = []
    for key, v in sorted(st["silences"].items()):
        if v.get("broken") and v.get("bc_deed_id") and not v.get("answered") and _one(
                conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                      "WHERE NOT (coalesce(r.via, '') IN $unk) RETURN d.id",
                {"c": v["by"], "d": v["bc_deed_id"], "unk": list(deeds.UNKNOWN_DOER_VIAS)}):
            v["answered"] = True
            due.append(dict(v))
            dirty = True
    if dirty:
        save_state(conn, st)
    for v in due:
        real = st["demands"].get(v["bm_id"])
        if real and _alive(conn, v["by"]) and not _captive(conn, v["by"]):
            _toll(conn, real, now_min, False)
            _expose(conn, real, now_min)
    return st


# A (knower, target, deed) found NOT blackmailable (public, abetted, a minor...) is not re-read for
# NEG_RECHECK_DAYS. Measured 10-31 on the world_fold probe: 89% of the ~280 pair reads a day came back
# empty, the same pairs every day, and the reads were 5 s of the 9 s game day. In-process memory only
# (a restart just re-reads): a NEW deed on the same pair is a different key and is read at once.
NEG_RECHECK_DAYS = 7
_NOT_BLACKMAILABLE = {}


def _bubble_knowers(conn, bubble, ks):
    if not bubble or not ks:
        return set()
    got = set(_residents_at(conn, bubble)) & ks
    rem = ks - got
    if rem:
        p = {"p": bubble, "ks": sorted(rem)}
        for q in (
            "MATCH (:LocationNode {id: $p})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"
            "(:LocationNode)<-[:SLEEPS_AT]-(c:Character) WHERE c.id IN $ks RETURN c.id",
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id IN $ks "
            "AND l.type = 'Hamlet' AND coalesce(l.blob, '') CONTAINS $p RETURN c.id",
        ):
            got |= {r[0] for r in _rows(conn, q, p)}
    return got


def _step_b(conn, today, now_min, events_out, st=None, pid=None):
    for key_ in [k_ for k_, d_ in _NOT_BLACKMAILABLE.items() if today - d_ >= NEG_RECHECK_DAYS or d_ > today]:
        del _NOT_BLACKMAILABLE[key_]
    own_st = st is None
    if st is None:
        st = load_state(conn)
    rows = _knower_candidates(conn, None, None, limit=400, kinds_only=True)
    if not rows:
        return st
    from db import deeds
    if pid is None:
        pid = _player(conn)
    bubble = _bubble()
    active_pairs = _active_pairs(st)
    seen, cand, by_pair = set(), [], {}
    wc = deeds.has_word_cols(conn)
    for r_row in rows:
        k, t, did, _m, _via, belief = r_row
        if (_via or "") in deeds.UNKNOWN_DOER_VIAS:
            continue
        by_pair.setdefault((k, t), []).append(r_row)
        bel_eff = deeds.belief_of(_via, belief) if wc else "believed"
        if bel_eff in ("disbelieved", "heard") or (k, t, did) in seen:
            continue
        seen.add((k, t, did))
        hold = st["holds"].get(_hold_key(k, t, did)) or {}
        if today - int(hold.get("last_demand_day", 0)) < ASK_COOLDOWN_DAYS and hold.get("last_demand_day"):
            continue
        if (k, t) in active_pairs:
            continue
        cand.append((k, t, did))
    if not cand:
        return st
    knowers = sorted({c[0] for c in cand})
    try:
        from db import lieges
        landed = lieges._top_titles(conn, knowers)
    except Exception:
        landed = {}
    ruler_first = {k: (0 if landed.get(k) else 1) for k in knowers}
    cand.sort(key=lambda c: (ruler_first[c[0]], c[0], c[1], c[2]))
    abet_by_k = {}
    for k_c, ref_id in _rows(
            conn, "MATCH (k:Character)-[:INVOLVED_IN]->(c:Deed) WHERE c.kind = 'concealment' "
                  "AND k.id IN $ks RETURN k.id, c.ref_id", {"ks": knowers}):
        abet_by_k.setdefault(k_c, set()).add(ref_id)
    ctx = {"minor": _minor_map(conn, {c[0] for c in cand} | {c[1] for c in cand}),
           "abet": abet_by_k, "active": active_pairs, "wc": wc}
    keep_asks = world = 0
    done_k = set()
    # One blackmailable_deeds read per (knower, target) for the whole scan, not one per candidate
    # deed (10-31: the same pair was re-read for every deed it shared, ~4000 reads over 14 days,
    # 5 s a day). Safe: a knower who opens a demand joins done_k and is never read again, and a
    # demand is keyed on its own from_cid, so no other knower's demand changes this read.
    pair_rows = {}
    bubble_cids = None
    no_llm = _no_llm()
    dirty = False
    try:
        for idx, (k, t, did) in enumerate(cand):
            if world >= MAX_WORLD_DEMANDS_PER_DAY:
                if not bubble or no_llm or keep_asks >= MAX_KEEP_ASKS_PER_DAY:
                    break
                if bubble_cids is None:
                    bubble_cids = _bubble_knowers(conn, bubble, {c[0] for c in cand[idx:] if c[0] not in done_k})
                if not bubble_cids:
                    break
                if k not in bubble_cids:
                    continue
            if k in done_k:
                continue
            if today - _NOT_BLACKMAILABLE.get((k, t, did), -10**9) < NEG_RECHECK_DAYS:
                continue
            if (k, t) not in pair_rows:
                pair_rows[(k, t)] = {d["deed_id"]: d for d in blackmailable_deeds(
                    conn, k, t, st=st, pid=pid, prefetched_rows=by_pair[(k, t)],
                    include_prose=False, ctx=ctx)}
            row = pair_rows[(k, t)].get(did)
            if not row:
                _NOT_BLACKMAILABLE[(k, t, did)] = today
            if not row or row["active_demand_id"]:
                continue
            done_k.add(k)
            in_keep = bool(bubble) and not no_llm and _live_place(conn, k) == bubble
            asked = False
            if in_keep:
                try:
                    from db import reaction_lane
                    asked = bool(reaction_lane.enriched(conn, k))
                except Exception as exc:
                    print(f"[blackmail] keep ask skipped: {exc}")
                if asked:
                    # only a soul actually asked spends the day's ask; a thin servant falls to the keyed rule
                    if keep_asks < MAX_KEEP_ASKS_PER_DAY:
                        keep_asks += 1
                        try:
                            reaction_lane.request(conn, k, "blackmail_ask",
                                                  {"deed_id": did, "targets": [t], "day": today}, now_min)
                        except Exception as exc:
                            print(f"[blackmail] keep ask skipped: {exc}")
                    continue
            if world >= MAX_WORLD_DEMANDS_PER_DAY:
                continue
            pick = npc_decide_demand(conn, k, t, row, None, today, st=st, ctx=ctx)
            _touch_hold(st, k, t, did, now_min)["last_demand_day"] = today
            dirty = True
            if not pick:
                continue
            world += 1
            kind = pick.pop("demand_kind")
            same = _live_place(conn, k) == _live_place(conn, t)
            face = same and t != pid
            res = open_demand(conn, k, t, did, kind, via="in_person" if face else "letter", now_min=now_min,
                              status="open" if face else "in_flight", _prevalidated=True, _st=st, **pick)
            if not res.get("ok"):
                continue
            dirty = False
            rec = res["demand"]
            if face:
                _land(conn, rec, npc_decide_response(conn, rec), now_min)
                ctx.pop("secret", None)
                ctx.pop("ring_of", None)
                pair_rows.clear()
            else:
                send_demand_letter(conn, rec, now_min)
            st = load_state(conn)
    except Exception:
        if dirty:
            save_state(conn, st)
        raise
    if dirty and own_st:
        save_state(conn, st)
    return st
