"""
ruler_mind.py - RULERS WHO REMEMBER AND DECIDE UNDER THE LORD'S EYES (user 11-05).

Two decisions of the user's:

  (1) A regent's and a ruler's decisions must be REMEMBERED by them: in idle turns and in
      dialogue they know what they decided (the child may ask 'why did you marry Edith to Sir
      Robert?').  -> `note` / `remember` write the decision into the per-soul DECISION LEDGER
      (db/decisions.py: kind, a data map, the model's own reason when a model chose), which is
      read back into every soul's dossier and idle context as DATA lines.

  (2) When the decider is IN VIEW - the child's REGENT, or the RULER whose castle the lord is in
      right now (word.lord_place == that ruler's seat) - the decision is made by the ruler's
      MODEL choosing among the SERVER's legal options; elsewhere the server picks as it always
      did.  -> `choose` / `choose_binary`.

THE FILTER (which decisions THIS module writes).  A decision is kept only when it TOUCHES THE
PLAYER (`touches`): the decider is the child's regent (everything he decides is in the ward's
name); or the player is a party; or the decider or the other party is a soul the player knows -
he has HAS_MET them, or they are his liege or his vassal.  An AI-to-AI decision between two
souls the player has never met, far away, writes nothing: the realm's own business is not a
ledger.  The ledger bounds itself (decisions.KEEP_PER_SOUL / PRUNE_DAYS).

THE ENTRY.  When the SERVER decided: a kind and data ({"what": 'Earl X accepted the alliance
offered by Y'}), no reason, no soul's voice.  When the MODEL chose: the same plus `reason`, the
model's own one-sentence reason.

THE CHOICE.  `choose(conn, decider, decision_kind, options, facts)`: `options` are the LEGAL
choices the server already computed, each {id, label (plain data), server_p (the server's odds
or weight)}; `facts` the DATA the server used.  The model is asked under RULER_CHOICE_SYS for
{"choice": <option id>, "reason": <one sentence>}.  The id is validated against the options.  No
model, an empty RULER_CHOICE_SYS, an illegal id, a spent day's budget, a decider out of view, a
writer held on this thread -> the server's own pick, with no call.  The call runs with NO world
writer held (world_manager.writing is for short sections; a held writer here is refused, never
waited out), and the callers re-check state after (a regent's answer goes through dp.answer, which
re-reads the instrument; the willingness rule is re-derived from the visit as it stands).

THE TICK NEVER WAITS ON THE MODEL (user 11-05, second pass).  choose() is called from the day
pass, where a 20 s model call would stall the clock and, in diplomacy.daily_step, leave the whole
state in memory while another thread's diplomacy write is lost.  So an in-view choice is
DEFERRED: the first call launches a BACKGROUND JOB (world_manager.background_job, no world writer
held, no connection touched - the payload is built on the caller's thread first) and returns
{"held": True}; the caller does NOT answer this pass (an instrument stays riding, a regent's sweep
skips it, the month's governing is retried tomorrow).  The job stores a RULING under (decision
kind, ref).  The NEXT pass calls choose() again, finds the ruling, checks its choice is still
among the options the server computes NOW (a choice no longer legal is the server's pick), and
returns it; the callers re-derive everything else from the state as it then stands, so a vanished
instrument is never resurrected.  No ruling after HOLD_MAX_S real seconds, or a failed job: the
server's own pick.  A request thread that is already waiting on a person (a face-to-face
proposal) passes sync=True and keeps the synchronous call.

PROMPT RULE.  RULER_CHOICE_SYS is the orchestrator's: this file only ships the empty constant
and the DATA payload.  The memory text is DATA, never a canned voice.
"""
import json
import threading
import time

# PROMPT (Opus, 11-05). No example lines (law).
RULER_CHOICE_SYS = (
    "You are a ruler in the year 1066 - a lord or lady who holds land, or a regent who rules "
    "in a child's name - and a decision of state is before you. The user message is JSON: who "
    "you are (name, traits, hidden traits, and the values you hold), what is to be decided, "
    "the choices open to you, and the facts of the matter, including how you regard the other "
    "party. Each choice carries server_p, how likely a ruler in your place would be to take "
    "it: a guide to what is prudent, not a command.\n"
    "Choose as THIS ruler would, by your own nature and values and your regard for those "
    "involved. A cautious ruler keeps to the prudent course; a proud, wrathful or ambitious one "
    "may not; a regent answers for a child's realm and its future as well as his own wishes. "
    "Choose only among the choices given, and judge only from the facts given.\n"
    "Reply STRICT JSON: {\"choice\": \"<the id of one choice>\", \"reason\": \"<one sentence "
    "in your own first person: why you choose it, as you would put it to yourself>\"}."
)

MAX_CALLS_PER_DAY = 4          # model calls per game day, across every decision kind
CALL_TIMEOUT_S = 20.0          # a decision that stalls the day pass is worth less than the day
MAX_REASON_CHARS = 220


HOLD_MAX_S = 45.0              # a pending ruling older than this is given up: the server's pick
RULING_TTL_DAYS = 3            # a stored ruling is good for this many game days

_BUDGET = {"day": None, "n": 0}
_MEMO = {}                     # (decision_kind, ref) -> choose() result, for the day
_RULINGS = {}                  # (decision_kind, ref) -> {state, choice, reason, t0, day, ttl}
_RETRY = []                    # [(key, fn)] one-shot events to redo once their ruling is in
_LOCK = threading.Lock()
_TLS = threading.local()       # .sync > 0: this thread has a person waiting on the answer


class synchronous:
    """`with ruler_mind.synchronous():` - a request thread with a person waiting on the answer
    (an offer handed over in person): choose() asks the model right here instead of holding."""

    def __enter__(self):
        _TLS.sync = int(getattr(_TLS, "sync", 0) or 0) + 1
        return self

    def __exit__(self, *exc):
        _TLS.sync = max(0, int(getattr(_TLS, "sync", 0) or 0) - 1)
        return False


# ------------------------------------------------------------------ plumbing

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _regency():
    from db import regency
    return regency


def _day_ord(conn):
    t = _regency()._today(conn)
    return t.toordinal() if hasattr(t, "toordinal") else int(t)


def _player(conn):
    try:
        return _regency()._player(conn)
    except Exception:
        return None


def _name(conn, cid):
    rows = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return (rows[0][0] if rows and rows[0][0] else "") or "one of the household"


def _roll_day(day):
    """A new game day: the call budget and the memo start again; spent rulings go."""
    if _BUDGET["day"] != day:
        _BUDGET["day"] = day
        _BUDGET["n"] = 0
        _MEMO.clear()
        with _LOCK:
            for k in [k for k, r in _RULINGS.items()
                      if r.get("state") != "pending"
                      and int(day) - int(r.get("day") or 0) > int(r.get("ttl") or RULING_TTL_DAYS)]:
                _RULINGS.pop(k, None)


def reset():
    """Forget the day's budget, memo, rulings and retries (a probe's clean slate)."""
    _BUDGET["day"] = None
    _BUDGET["n"] = 0
    _MEMO.clear()
    with _LOCK:
        _RULINGS.clear()
        del _RETRY[:]
        _RETRY_SPEC.clear()
    _SAVED[0] = None


def calls_today():
    return int(_BUDGET["n"])


# ------------------------------------------------------------------ who is in view

def _seats(conn, cid):
    """The fort ids that are `cid`'s seat (word.seat_of's bed, regency's resolved seat)."""
    out = set()
    try:
        from db import word
        s = word.seat_of(conn, cid)
        if s:
            out.add(s)
    except Exception:
        pass
    try:
        s = _regency()._seat_of_ruler(conn, cid)
        if s:
            out.add(s)
    except Exception:
        pass
    return out


def in_view(conn, decider):
    """Is `decider` deciding under the lord's eyes?  The child's REGENT (always: the ward's realm
    is decided before him), or the RULER whose castle the lord is standing in right now
    (word.lord_place == the ruler's seat).  The player himself is never 'in view'."""
    try:
        pid = _player(conn)
        if not pid or not decider or decider == pid:
            return False
        from db import regency_rule
        ward = regency_rule.rules(conn)
        if ward and ward.get("regent_cid") == decider:
            return True
        from db import word
        place = word.lord_place(conn, pid)
        if not place:
            return False
        return place in _seats(conn, decider)
    except Exception as exc:
        print(f"[ruler_mind] in_view skipped: {exc}")
        return False


def _writer_held():
    """True when THIS thread is inside a world_manager.writing() section: no model call there."""
    try:
        import world_manager
        return int(getattr(world_manager._bg_tls, "writing", 0) or 0) > 0
    except Exception:
        return False


def _client():
    try:
        from db import post_engine
        return post_engine.model_client()
    except Exception:
        return None


def model_available():
    """Is there a model to ask?  (No model: a choice is never held, the server's pick stands.
    The probe replaces this with the stub.)"""
    return _client() is not None


def _call_model(system, payload, max_tokens=240, timeout=None):
    """One short JSON decision from the decider's model: the parsed dict, or None.  The probe
    replaces this function; never a live model in a probe."""
    if not (system or "").strip():
        return None
    client = _client()
    if client is None:
        return None
    try:
        from llm_util import chat_json
        return chat_json(client, system, json.dumps(payload, ensure_ascii=False),
                         temperature=0.5, max_tokens=max_tokens,
                         timeout=timeout or CALL_TIMEOUT_S)
    except Exception as exc:
        print(f"[ruler_mind] model call failed: {exc}")
        return None


# ------------------------------------------------------------------ the choice

def _clean_options(options):
    out, seen = [], set()
    for o in options or []:
        if not isinstance(o, dict):
            continue
        oid = str(o.get("id") if o.get("id") is not None else "").strip()
        if not oid or oid in seen:
            continue
        seen.add(oid)
        try:
            sp = round(float(o.get("server_p", 0.0) or 0.0), 3)
        except (TypeError, ValueError):
            sp = 0.0
        out.append({"id": oid, "label": str(o.get("label") or oid)[:160], "server_p": sp})
    return out


def _server_pick(opts, server_pick):
    ids = [o["id"] for o in opts]
    if server_pick is not None and str(server_pick) in ids:
        return str(server_pick)
    best = None
    for o in opts:                         # the highest server_p; the first listed wins a tie
        if best is None or o["server_p"] > best["server_p"]:
            best = o
    return best["id"] if best else ""


def _decider_card(conn, decider):
    card = {"name": _name(conn, decider)}
    try:
        rows = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits",
                     {"c": decider})
        if rows:
            card["traits"] = [str(t) for t in (rows[0][0] or [])]
            card["hidden_traits"] = [str(t) for t in (rows[0][1] or [])]
    except Exception:
        pass
    try:
        from db import temperament
        v = temperament.values_of(conn, decider)
        card["values"] = {str(k): int(x) for k, x in (v or {}).items()}
    except Exception:
        pass
    return card


def payload_for(conn, decider, decision_kind, opts, facts, day):
    """The DATA the model reads, exactly (keys): decider, decision, options, facts, day."""
    return {"decider": _decider_card(conn, decider), "decision": str(decision_kind),
            "options": opts, "facts": facts if facts is not None else {}, "day": int(day)}


def _valid_pick(out, opts):
    """(choice, reason) when the model's reply names one of the legal options, else (None, '')."""
    if not isinstance(out, dict):
        return None, ""
    pick = str(out.get("choice") if out.get("choice") is not None else "").strip()
    if pick not in [o["id"] for o in opts]:
        return None, ""
    return pick, " ".join(str(out.get("reason") or "").split())[:MAX_REASON_CHARS]


def _job(key, system, wire, token):
    """The background half of a deferred choice: ONE model call with no world writer held and no
    connection touched, then the ruling is stored for the next pass."""
    out = None
    try:
        import world_manager
        with world_manager.background_job("ruler_choice") as ok:
            if ok:
                out = _call_model(system, wire)
    except Exception as exc:
        print(f"[ruler_mind] ruling job failed: {exc}")
    with _LOCK:
        r = _RULINGS.get(key)
        if r is None or r.get("state") != "pending" or r.get("token") != token:
            return                         # given up (timed out) or reset while it ran
        if isinstance(out, dict):
            r.update(state="done", out=out)
        else:
            r.update(state="failed")


def _launch(key, system, payload, day, ttl):
    token = f"{time.monotonic():.6f}"
    with _LOCK:
        _RULINGS[key] = {"state": "pending", "t0": time.monotonic(), "day": int(day),
                         "ttl": int(ttl), "token": token, "holds": 0, "wall": time.time()}
    threading.Thread(target=_job, args=(key, system, payload, token),
                     name="ruler-choice", daemon=True).start()


def choose(conn, decider, decision_kind, options, facts, ref="", server_pick=None, sync=False,
           ttl_days=RULING_TTL_DAYS):
    """The decider's choice among the server's legal `options` ([{id, label, server_p}]).

    -> {"choice": id, "reason": str, "source": "model"|"server", "asked": bool, "held": bool}.
    `ref` (the instrument / visit / contract id) memoises the answer for the game day and keys
    the deferred ruling.  `server_pick` is the option the server's own rule (its keyed die)
    already chose; without it the highest server_p stands.
    Out of view, with no model, an empty system constant or a spent day's budget the server's
    pick is returned and no call is made.

    IN VIEW with a model the call is DEFERRED (see the module doc): the first call returns
    {"held": True, "source": "server"} after launching a background job - the caller must NOT
    act on it this pass - and a later call returns the stored ruling.  `sync=True` (a request
    thread with a person waiting) asks the model right here instead, and refuses with the
    server's pick when a world writer is held on this thread."""
    opts = _clean_options(options)
    res = {"choice": _server_pick(opts, server_pick), "reason": "", "source": "server",
           "asked": False, "held": False}
    if len(opts) < 2 or not in_view(conn, decider):
        return res
    sync = bool(sync or int(getattr(_TLS, "sync", 0) or 0) > 0)
    day = _day_ord(conn)
    _roll_day(day)
    ref = str(ref) if ref else ""
    key = (str(decision_kind), ref) if ref else None
    if key and key in _MEMO:
        return dict(_MEMO[key])
    if not (RULER_CHOICE_SYS or "").strip():
        if key:
            _MEMO[key] = dict(res)
        return res
    if sync:
        if _writer_held() or _BUDGET["n"] >= MAX_CALLS_PER_DAY:
            if key:
                _MEMO[key] = dict(res)
            return res
        _BUDGET["n"] += 1
        res["asked"] = True
        out = _call_model(RULER_CHOICE_SYS,
                          payload_for(conn, decider, decision_kind, opts, facts, day))
        pick, reason = _valid_pick(out, opts)
        if pick is not None:
            res.update(choice=pick, reason=reason, source="model")
        elif isinstance(out, dict):
            print(f"[ruler_mind] {decision_kind}: illegal choice, the server's pick stands")
        if key:
            _MEMO[key] = dict(res)
        return res
    if key is None:                       # nothing to find a ruling by next pass
        key = (str(decision_kind), f"{decider}|{','.join(o['id'] for o in opts)}")
    load(conn)                            # holds saved before a restart (once per connection)
    with _LOCK:
        ruling = _RULINGS.get(key)
        if ruling is not None and ruling.get("state") != "pending" \
                and int(day) - int(ruling.get("day") or 0) > int(ruling.get("ttl") or ttl_days):
            _RULINGS.pop(key, None)       # stale: a new day's question
            ruling = None
        if ruling is not None and ruling.get("state") == "pending":
            if time.monotonic() - ruling["t0"] > HOLD_MAX_S:
                ruling.update(state="failed")      # given up: a late answer is dropped
                print(f"[ruler_mind] {decision_kind}: no ruling in {HOLD_MAX_S:.0f}s, "
                      f"the server's pick stands")
            else:
                ruling["holds"] = int(ruling.get("holds") or 0) + 1
                res["held"] = True
                return res
    if ruling is not None:                     # done or failed: use it
        res["asked"] = True
        if ruling.get("state") == "done":
            pick, reason = _valid_pick(ruling.get("out"), opts)
            if pick is not None:
                res.update(choice=pick, reason=reason, source="model")
            else:
                print(f"[ruler_mind] {decision_kind}: the ruling is no longer a legal "
                      f"choice, the server's pick stands")
        _MEMO[key] = dict(res)
        return res
    if _BUDGET["n"] >= MAX_CALLS_PER_DAY or not model_available():
        _MEMO[key] = dict(res)
        return res
    _BUDGET["n"] += 1
    _launch(key, RULER_CHOICE_SYS,
            payload_for(conn, decider, decision_kind, opts, facts, day), day, ttl_days)
    save(conn)
    res["asked"] = True
    res["held"] = True
    return res


def ruling_choice(decision_kind, ref):
    """The id of a model ruling that is IN (done, not stale) under (decision_kind, ref), else
    None: a periodic dice-driven decision (a regent's war) reads it before its dice."""
    with _LOCK:
        r = _RULINGS.get((str(decision_kind), str(ref)))
        if r and r.get("state") == "done" and isinstance(r.get("out"), dict):
            c = r["out"].get("choice")
            return str(c).strip() if c is not None else None
    return None


def choose_binary(conn, decider, decision_kind, accept, p, facts, ref="", can_accept=True,
                  accept_label="accept", refuse_label="refuse", sync=False):
    """choose() for an accept / refuse verdict the server's keyed die already struck.  `accept`:
    the server's verdict; `p`: its odds of accepting; `can_accept` False when a hard rule bars
    accepting (only 'refuse' is then legal and nothing is asked).
    -> {"accept": bool, "choice": ..., "reason", "source", "asked", "held"} (the choose() dict
    plus the verdict); a "held" result is not an answer."""
    if not can_accept:
        return {"accept": False, "choice": "refuse", "reason": "", "source": "server",
                "asked": False, "held": False}
    try:
        p = float(p)
    except (TypeError, ValueError):
        p = 1.0 if accept else 0.0
    r = choose(conn, decider, decision_kind,
               [{"id": "accept", "label": accept_label, "server_p": p},
                {"id": "refuse", "label": refuse_label, "server_p": round(1.0 - p, 3)}],
               facts, ref=ref, server_pick="accept" if accept else "refuse", sync=sync)
    r["accept"] = r["choice"] == "accept"
    return r


# ------------------------------------------------------------------ one-shot events

def retry_when_ready(decision_kind, ref, fn, conn=None, handler=None, args=None):
    """A one-shot event (a letter read) whose choice was HELD and has no pass of its own to come
    round again: `fn()` is run by drain() once the ruling is in (or given up).  One entry per
    (decision_kind, ref).  With `conn`, `handler` (a name registered by register_handler) and
    `args` (a small JSON-able dict) the entry is also SAVED (GameState.ruler_holds) and, after a
    restart, re-armed from the handler: `fn` itself is not saved."""
    key = (str(decision_kind), str(ref))
    with _LOCK:
        if not any(k == key for k, _f in _RETRY):
            _RETRY.append((key, fn))
            if handler:
                _RETRY_SPEC[key] = {"handler": str(handler), "args": dict(args or {})}
    if conn is not None and handler:
        save(conn)


def drain(conn=None):
    """Run the retries whose ruling is no longer pending.  Called once a day from
    diplomacy.daily_step after its state is saved (nothing held).  -> how many ran."""
    if conn is not None:
        load(conn)
        save(conn)                    # a ruling that came in since the last save is kept
    with _LOCK:
        due = [(k, f) for k, f in _RETRY
               if (_RULINGS.get(k) or {}).get("state") != "pending"
               or time.monotonic() - (_RULINGS.get(k) or {}).get("t0", 0) > HOLD_MAX_S]
        for item in due:
            _RETRY.remove(item)
            _RETRY_SPEC.pop(item[0], None)
    n = 0
    for _k, f in due:
        try:
            f()
            n += 1
        except Exception as exc:
            print(f"[ruler_mind] retry failed: {exc}")
    if conn is not None:
        save(conn)
    return n


# ------------------------------------------------------------------ surviving a restart
# The held in-view choices (_RULINGS) and the one-shot retries waiting on them (_RETRY) are kept
# in GameState.ruler_holds as a SMALL JSON, so a game closed while a ruler's model was being
# asked answers on reopening: a retry is re-armed from its registered HANDLER (a name and a few
# plain args - the closure itself is not saved) and runs at the next daily drain; a ruling that
# was still pending when the game closed lost its background job, so it is read as asked
# HOLD_MAX_S-old-or-less by the wall clock it was asked at: past that the server's pick applies,
# a done ruling is simply used.  The write is one small SET outside any explicit transaction of
# ours (never a big string inside a txn: Kuzu rollback law); it is skipped when unchanged.

_HANDLERS = {}                 # name -> fn(conn, args)
_RETRY_SPEC = {}               # key -> {"handler", "args"}: the retries that can be saved
_SAVED = [None]                # the JSON last written / loaded (no rewrite when unchanged)
_MAX_SAVED_RULINGS = 40
_COLUMN = "ruler_holds"


def register_handler(name, fn):
    """`fn(conn, args)` re-runs a saved retry after a restart (conn: the live connection)."""
    _HANDLERS[str(name)] = fn


def _handler_for(name):
    fn = _HANDLERS.get(name)
    if fn is None and "." in name:           # 'visits.apply_npc_answer' -> import db.visits
        try:
            import importlib
            importlib.import_module("db." + name.split(".", 1)[0])
        except Exception as exc:
            print(f"[ruler_mind] handler module for {name} not loaded: {exc}")
        fn = _HANDLERS.get(name)
    return fn


def _ensure_column(conn):
    if conn.__dict__.get("_sov_ddl_ruler_holds") or conn.__dict__.get("_sov_ddl_migrations"):
        return
    conn.__dict__["_sov_ddl_ruler_holds"] = True
    try:
        conn.execute(f"ALTER TABLE GameState ADD {_COLUMN} STRING DEFAULT ''")
    except Exception:
        pass                                   # already there


def _snapshot():
    """The state as a small JSON string ('' when there is nothing to keep)."""
    with _LOCK:
        rulings = []
        for (kind, ref), r in list(_RULINGS.items())[-_MAX_SAVED_RULINGS:]:
            item = {"kind": kind, "ref": ref, "state": r.get("state"), "day": int(r.get("day") or 0),
                    "ttl": int(r.get("ttl") or RULING_TTL_DAYS),
                    "asked_wall": round(float(r.get("wall") or time.time()), 1)}
            if r.get("state") == "done" and isinstance(r.get("out"), dict):
                item["out"] = {"choice": r["out"].get("choice"),
                               "reason": str(r["out"].get("reason") or "")[:MAX_REASON_CHARS]}
            rulings.append(item)
        retries = [{"kind": k[0], "ref": k[1], **_RETRY_SPEC[k]}
                   for k, _f in _RETRY if k in _RETRY_SPEC]
    if not rulings and not retries:
        return ""
    return json.dumps({"rulings": rulings, "retries": retries}, ensure_ascii=False)


def save(conn):
    """Write the held choices to GameState.ruler_holds (skipped when unchanged). -> True when
    written. Never raises."""
    try:
        text = _snapshot()
        if text == _SAVED[0]:
            return False
        _ensure_column(conn)
        conn.execute(f"MATCH (g:GameState) SET g.{_COLUMN} = $s", {"s": text})
        _SAVED[0] = text
        return True
    except Exception as exc:
        print(f"[ruler_mind] holds not saved: {exc}")
        return False


def load(conn, force=False):
    """Reload the saved holds into memory ONCE per connection (a reopened world, a boot). Keys
    already in memory are never overwritten (a fold's reopen must not clobber a live job).
    -> how many rulings + retries were restored. Never raises."""
    if conn is None or (conn.__dict__.get("_sov_rm_loaded") and not force):
        return 0
    conn.__dict__["_sov_rm_loaded"] = True
    n = 0
    try:
        _ensure_column(conn)
        rows = _rows(conn, f"MATCH (g:GameState) RETURN g.{_COLUMN}")
        raw = rows[0][0] if rows and rows[0][0] else ""
        _SAVED[0] = raw or ""
        data = json.loads(raw) if raw else {}
    except Exception as exc:
        print(f"[ruler_mind] holds not loaded: {exc}")
        return 0
    wall = time.time()
    mono = time.monotonic()
    with _LOCK:
        for it in data.get("rulings") or []:
            try:
                key = (str(it["kind"]), str(it["ref"]))
                if key in _RULINGS:
                    continue
                age = max(0.0, wall - float(it.get("asked_wall") or wall))
                r = {"state": it.get("state") or "failed", "t0": mono - age,
                     "day": int(it.get("day") or 0), "ttl": int(it.get("ttl") or RULING_TTL_DAYS),
                     "token": "", "holds": 0, "wall": float(it.get("asked_wall") or wall)}
                if r["state"] == "done" and isinstance(it.get("out"), dict):
                    r["out"] = it["out"]
                elif r["state"] == "done":
                    r["state"] = "failed"
                _RULINGS[key] = r
                n += 1
            except Exception:
                continue
        for it in data.get("retries") or []:
            try:
                key = (str(it["kind"]), str(it["ref"]))
                if any(k == key for k, _f in _RETRY):
                    continue
                name, args = str(it["handler"]), dict(it.get("args") or {})
                fn = _make_replay(conn, name, args)
                _RETRY.append((key, fn))
                _RETRY_SPEC[key] = {"handler": name, "args": args}
                n += 1
            except Exception:
                continue
    return n


def _make_replay(conn, name, args):
    def _run():
        h = _handler_for(name)
        if h is None:
            print(f"[ruler_mind] no handler {name}: the held retry is dropped")
            return
        try:
            import world_manager
            live = world_manager.live_conn(conn)
        except Exception:
            live = conn
        h(live, args)
    return _run


def reason_of(decision_kind, ref):
    """The model's reason for a choice made today under (decision_kind, ref), '' when the server
    decided (or nothing was asked)."""
    r = _MEMO.get((str(decision_kind), str(ref)))
    return (r or {}).get("reason", "") if (r or {}).get("source") == "model" else ""


def spend(decision_kind, ref):
    """A ruling acted on is SPENT: it answers the occasion it was asked for and never a later
    one (a regent's war ruling read by a later week's dice - 11-05). Saved at the next save()."""
    key = (str(decision_kind), str(ref))
    with _LOCK:
        _RULINGS.pop(key, None)
    _MEMO.pop(key, None)


def forget(decision_kind, ref):
    """The server overrode the model's choice under (decision_kind, ref): its reason no longer
    explains what was done and must not ride into the memory."""
    _MEMO.pop((str(decision_kind), str(ref)), None)


def reconcile(decision_kind, ref, final_choice):
    """After the server's last word: if what was finally DONE is not what the model chose
    (a consent that failed, a rule that overrode), drop its reason."""
    r = _MEMO.get((str(decision_kind), str(ref)))
    if r is not None and r.get("choice") != final_choice:
        forget(decision_kind, ref)


def regard_facts(conn, decider, other):
    """The decider's feelings toward `other`, as DATA for a choice's facts."""
    out = {"name": _name(conn, other) if other else ""}
    for key, table in (("opinion", "OPINION_OF"), ("trust", "TRUST_OF")):
        try:
            rows = _rows(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                               "(b:Character {id: $b}) RETURN r.score",
                         {"a": decider, "b": other})
            out[key] = int(rows[0][0]) if rows and rows[0][0] is not None else 0
        except Exception:
            out[key] = 0
    return out


# ------------------------------------------------------------------ the memory

def known_to_player(conn, cid):
    """A soul the player knows: he has HAS_MET them, or they are his liege or his vassal."""
    pid = _player(conn)
    if not pid or not cid:
        return False
    if cid == pid:
        return True
    try:
        if _rows(conn, "MATCH (a:Character {id: $p})-[:HAS_MET]-(b:Character {id: $c}) "
                       "RETURN b.id ORDER BY b.id", {"p": pid, "c": cid}):
            return True
    except Exception as exc:
        print(f"[ruler_mind] HAS_MET unread for {cid}: {exc}")
    try:
        from db import lieges
        if lieges.liege_of(conn, pid) == cid or lieges.liege_of(conn, cid) == pid:
            return True
    except Exception:
        pass
    return False


def touches(conn, decider, others=()):
    """Does this decision touch the player's realm or a soul the player knows?  (The memory
    filter - see the module doc.)  The player's own decisions are never remembered here."""
    pid = _player(conn)
    if not pid or not decider or decider == pid:
        return False
    try:
        from db import regency_rule
        ward = regency_rule.rules(conn)
        if ward and ward.get("regent_cid") == decider:
            return True
    except Exception:
        pass
    people = [decider] + [o for o in (others or ()) if o]
    if pid in people:
        return True
    return any(known_to_player(conn, c) for c in dict.fromkeys(people))



# the decision-kind a choice was made under (the choose() memo key) -> the ledger's kind
LEDGER_KIND = {
    "alliance_offer": "alliance_answered",
    "alliance_offered": "alliance_offered",
    "match_offer": "match_answered",
    "match_proposed": "match_proposed",
    "peace_offer": "peace_answered",
    "peace_offered": "peace_offered",
    "ransom_demand": "ransom_answered",
    "declare_war": "war_declared",
    "visit_answer": "visit_answered",
    "set_tax": "tax_set",
}


def remember(conn, decider, decision_kind, line, others=(), ref="", force=False):
    """Write the decider's DECISION into the ledger (decisions.record), if it touches the player
    (`force` skips the filter).  `line`: the plain third-person statement of what was decided
    (a str, stored as {"what": line}) or a ready data dict.  When the model chose it
    (choose() under the same (decision_kind, ref) today) its own one-line reason is stored as the
    entry's `reason`; a server decision has none.  -> True when written.  Never raises."""
    try:
        if not decider:
            return False
        if not force and not touches(conn, decider, others):
            return False
        data = dict(line) if isinstance(line, dict) else {"what": " ".join(str(line or "").split())}
        if not data:
            return False
        reason = reason_of(decision_kind, ref) if ref else ""
        from db import decisions
        return decisions.record(conn, decider, LEDGER_KIND.get(decision_kind, decision_kind),
                                data, reason=reason)
    except Exception as exc:
        print(f"[ruler_mind] decision not kept ({decision_kind}): {exc}")
        return False


def note(conn, decider, decision_kind, line, others=(), ref="", force=False):
    """remember() under the name the decision sites call."""
    return remember(conn, decider, decision_kind, line, others=others, ref=ref, force=force)
