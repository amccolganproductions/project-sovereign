"""
decisions.py - THE DECISION LEDGER: what every soul decided lately (user 11-05).

"A soul should know what it decided": the child may ask his uncle why Edith was promised to Sir
Robert; a maid may be asked why she went to look for the steward. ONE general per-soul ledger,
read into the dialogue dossier and the idle context of ANY soul as DATA lines.

STORE.  Kuzu node `Decision` (id, cid, kind, data, reason, day, minute) hung off the soul by the
rel `DECIDED` (Character -> Decision): reading a soul's last few is one adjacency walk from the
soul, never a table scan.  Created at boot by schema.POST_BIRTH_MIGRATIONS and again, lazily,
by ensure_schema (a world older than the table).  Every STRING column is written, '' when
empty (Kuzu NULL-insert law).  Rows are tiny: nothing here updates a big string.  A new write is
one CREATE node + one CREATE rel, outside any transaction of ours.

BOUNDS.  KEEP_PER_SOUL newest rows per soul; anything older than PRUNE_DAYS goes with the next
write of that soul (so the table is bounded without a world-wide sweep).

AN ENTRY IS DATA, never a first-person sentence:
    kind    what sort of decision (the vocabulary below; free-form kinds are allowed)
    data    {what, with/to whom, outcome ...}: a dict of short plain values
    reason  the model's OWN one-line reason when a model chose; '' when the server decided
    day / minute   the game day ordinal and minute of the day

KINDS (the vocabulary; the second pass wires the rest):
    written by ruler_mind / regency_rule now:
        alliance_answered  alliance_offered  match_answered  match_proposed  peace_answered
        peace_offered  ransom_answered  war_declared  war_held  visit_answered  tax_set
        work_begun  regent_decision
    written by the idle engine (_execute's tail: kind = what the soul chose, data = who / outcome,
    reason = its own reasoning line) - sought_out confronted followed wrote_letter told_news
    preached talked_with joined_talk flirted sought_company sought_intimacy began_courtship
    began_scheme advanced_plot resolved seek_physician tended_patient led_the_lord and the
    plot / crime / door / bribe / visit-ask intents under their own names - and by
    main.follow_request (follow_request_answered):
    written by the server lanes: pursuit (span) reply_letter (post_engine.create_reply)
    wrote_letter (correspondence) petition_brought (petitions) stand_in_decision (regency)
    visit_proposed visit_answered stay_answered visit_judged come_anyway (visits)

READING.  `recent(conn, cid, limit=6, days=14, today=day)` -> dated DATA lines, newest first;
`block(...)` -> [HEADER, "  - line", ...] ([] when there is nothing).  The result is cached per
(connection, soul, day) until the next `record`, so a pulse that reads the block for a soul
with no decisions costs a dict lookup.  Rendered in: main.py's parley prompt (the soul's own
thread, SECTION 0.95) and `letter_dossier`; idle_engine._build_context (`decided_lately`),
printed by _decide_llm with the goals.
"""
import json
import zlib

KEEP_PER_SOUL = 24
PRUNE_DAYS = 90
RECENT_DAYS = 14
SHOWN = 6
# PROMPT (Opus, 11-05): the block's one line of framing for the dialogue and idle models.
HEADER = ("WHAT YOU HAVE DECIDED LATELY (your own recent choices and, where you had one, your "
          "reason; you remember them, and may speak of them or keep them to yourself as you "
          "would):")
MAX_VALUE_CHARS = 160
MAX_REASON_CHARS = 220

_VER = [0]            # bumped by every record(): the read cache is valid for one version
_CACHE = {}


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


_DDL = (
    "CREATE NODE TABLE Decision (id STRING, cid STRING DEFAULT '', kind STRING DEFAULT '', "
    "data STRING DEFAULT '', reason STRING DEFAULT '', day INT64 DEFAULT 0, "
    "minute INT64 DEFAULT 0, PRIMARY KEY (id))",
    "CREATE REL TABLE DECIDED (FROM Character TO Decision)",
)


def ready(conn):
    """True when the tables are known to stand on this connection (the boot migrations ran, or
    ensure_schema did): a writer INSIDE a transaction asks this first, because the DDL would
    auto-commit it (Kuzu law 4)."""
    return bool(conn is not None and (conn.__dict__.get("_sov_ddl_decisions")
                                      or conn.__dict__.get("_sov_ddl_migrations")))


def ensure_schema(conn):
    """Idempotent; the DDL is TRIED once per connection (a retry would auto-commit a caller's
    open transaction, Kuzu law 4). The same statements ride schema.POST_BIRTH_MIGRATIONS, so
    a connection whose migrations ran needs no DDL."""
    if conn is None or ready(conn):
        return
    for stmt in _DDL:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    conn.__dict__["_sov_ddl_decisions"] = True


def _today_minute(conn):
    import datetime
    rows = _rows(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    d = rows[0][0] if rows and rows[0][0] is not None else datetime.date(1066, 1, 1)
    t = int(rows[0][1]) if rows and rows[0][1] is not None else 480
    return d.toordinal(), t


def _clean_data(data):
    out = {}
    for k, v in (data or {}).items():
        if v is None or v == "" or v == [] or v == {}:
            continue
        if isinstance(v, (list, tuple)):
            v = ", ".join(str(x) for x in v if x not in (None, ""))
        elif isinstance(v, bool):
            v = "yes" if v else "no"
        out[str(k)] = " ".join(str(v).split())[:MAX_VALUE_CHARS]
    return out


def record(conn, cid, kind, data=None, reason="", day=None, minute=None):
    """Write one decision of `cid`. -> True when a row was written (False for an exact repeat
    the same day, a missing soul or any failure). Never raises."""
    try:
        if not cid or not kind:
            return False
        ensure_schema(conn)
        if day is None or minute is None:
            d0, m0 = _today_minute(conn)
            day = d0 if day is None else int(day)
            minute = m0 if minute is None else int(minute)
        d = _clean_data(data)
        reason = " ".join(str(reason or "").split())[:MAX_REASON_CHARS]
        body = json.dumps(d, ensure_ascii=False, sort_keys=False)
        did = f"dec_{cid}_{int(day)}_{zlib.crc32((str(kind) + body + reason).encode('utf-8')):08x}"
        if _rows(conn, "MATCH (x:Decision {id: $id}) RETURN x.id", {"id": did}):
            return False
        conn.execute(
            "CREATE (x:Decision {id: $id, cid: $c, kind: $k, data: $d, reason: $r, "
            "day: $day, minute: $m})",
            {"id": did, "c": cid, "k": str(kind), "d": body, "r": reason,
             "day": int(day), "m": int(minute)})
        conn.execute("MATCH (c:Character {id: $c}), (x:Decision {id: $id}) "
                     "CREATE (c)-[:DECIDED]->(x)", {"c": cid, "id": did})
        _prune(conn, cid, int(day))
        _VER[0] += 1
        return True
    except Exception as exc:
        print(f"[decisions] not kept ({kind}): {exc}")
        return False


def _prune(conn, cid, today):
    rows = _rows(conn, "MATCH (c:Character {id: $c})-[:DECIDED]->(x:Decision) "
                       "RETURN x.id, x.day ORDER BY x.day DESC, x.minute DESC, x.id DESC",
                 {"c": cid})
    doomed = [r[0] for i, r in enumerate(rows)
              if i >= KEEP_PER_SOUL or int(r[1] or 0) < today - PRUNE_DAYS]
    if doomed:
        conn.execute("MATCH (x:Decision) WHERE x.id IN $ids DETACH DELETE x", {"ids": doomed})


def _norm_reason(text):
    return " ".join(str(text or "").split()).lower().rstrip(".,;:!?\"'…-—–").strip()


def _collapse_key(kind, data, day):
    """Same-day collapse key for rows sharing (kind, with, outcome). Rows lacking both
    'with' and 'outcome' (e.g. distinct {'what': ...} entries) do not collapse together."""
    if "with" not in data and "outcome" not in data:
        return None
    extra = tuple(sorted((k, v) for k, v in data.items() if k not in ("with", "outcome")))
    return (int(day), str(kind), str(data.get("with") or ""),
            str(data.get("outcome") or ""), extra)


def _line(kind, data, reason, day, count=1):
    import datetime
    bits = [str(kind).replace("_", " ")]
    parts = [f"{k}: {v}" for k, v in data.items()]
    text = bits[0] + ("; " + "; ".join(parts) if parts else "")
    if count == 2:
        text += " (twice)"
    elif count > 2:
        text += f" ({count} times)"
    if reason:
        text += f"; reason: {reason}"
    try:
        from db import when as _when
        return _when.dated(text, datetime.date.fromordinal(int(day)))
    except Exception:
        return text


def recent(conn, cid, limit=SHOWN, days=RECENT_DAYS, today=None, shown_reasons=None):
    """The soul's last `limit` decisions within `days`, as dated DATA lines, newest first.
    Collapses same-day rows with equal (kind, with, outcome) before applying `limit`, and
    omits reasons identical (normalised) to `shown_reasons` or an earlier row.
    [] for a soul with none (the common case: one cached adjacency walk per day)."""
    if not cid:
        return []
    try:
        if today is None:
            today = _today_minute(conn)[0]
        today = int(today)
        if isinstance(shown_reasons, str):
            shown_reasons = (shown_reasons,)
        shown_norm = set()
        for sr in (shown_reasons or ()):
            c = " ".join(str(sr or "").split())
            if not c:
                continue
            nr = _norm_reason(c)
            if nr:
                shown_norm.add(nr)
            if len(c) > MAX_REASON_CHARS:
                nr_cut = _norm_reason(c[:MAX_REASON_CHARS])
                if nr_cut:
                    shown_norm.add(nr_cut)
        # cache the raw collapsed rows only: limit and shown_reasons are applied to a copy
        # below, so callers asking with other reasons or limits share one walk per day
        key = (id(conn), cid, today, int(days))
        hit = _CACHE.get(key)
        if hit is not None and hit[0] == _VER[0]:
            entries = hit[1]
        else:
            rows = _rows(conn, "MATCH (c:Character {id: $c})-[:DECIDED]->(x:Decision) "
                               "WHERE x.day >= $since "
                               "RETURN x.kind, x.data, x.reason, x.day "
                               "ORDER BY x.day DESC, x.minute DESC, x.id DESC",
                         {"c": cid, "since": today - int(days)})
            entries = []
            by_key = {}
            for kind, raw, reason, day in rows:
                try:
                    data = json.loads(raw) if raw else {}
                except (TypeError, ValueError):
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                day_i = int(day or 0)
                reason_s = str(reason or "").strip()
                ck = _collapse_key(kind, data, day_i)
                if ck is not None and ck in by_key:
                    hit_e = by_key[ck]
                    hit_e["count"] += 1
                    if reason_s:
                        hit_e["reasons"].append(reason_s)
                    continue
                entry = {"kind": kind, "data": data,
                         "reasons": [reason_s] if reason_s else [],
                         "day": day_i, "count": 1}
                if ck is not None:
                    by_key[ck] = entry
                entries.append(entry)
            if len(_CACHE) > 4000:
                _CACHE.clear()
            _CACHE[key] = (_VER[0], entries)
        seen = set(shown_norm)
        lines = []
        for entry in entries[:max(0, int(limit))]:
            # the first of the collapsed reasons not already shown (none left: no reason)
            r = ""
            for cand in entry["reasons"]:
                nr = _norm_reason(cand)
                if nr and nr in seen:
                    continue
                r = cand
                if nr:
                    seen.add(nr)
                break
            lines.append(_line(entry["kind"], entry["data"], r, entry["day"],
                               count=entry["count"]))
        return lines
    except Exception as exc:
        # a world older than the table: no ledger yet is no decisions
        print(f"[decisions] unread for {cid}: {exc}")
        return []


def block(conn, cid, limit=SHOWN, days=RECENT_DAYS, today=None, shown_reasons=None):
    """[HEADER, '  - line', ...] for a dossier / idle context, or [] with nothing to show.
    DATA lines under a bare label - no prompt prose."""
    lines = recent(conn, cid, limit=limit, days=days, today=today,
                   shown_reasons=shown_reasons)
    return ([HEADER] + [f"  - {x}" for x in lines]) if lines else []
