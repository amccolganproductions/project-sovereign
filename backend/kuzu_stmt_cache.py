"""Prepared-statement reuse for kuzu.Connection.execute — the session-long slowdown.

THE LEAK (measured 2026-10-14, kuzu 0.11.3, Windows): every `conn.execute(query,
params)` with a non-empty params dict makes a fresh native PreparedStatement,
and each one leaks ~230 KB that is never given back. The same query with its
values inlined leaks nothing, and ONE statement prepared and executed 300 times
leaks nothing either. The backend runs ~100 parameterised queries to build one
dialogue prompt, so a lively household grew the process by ~16 MB per spoken
line; reads slowed as the heap swelled (dossier build 0.25 s -> 1.9 s after a few
hundred lines, /api/room 0.4 s -> 5 s across a 46-minute session) and every
restart "fixed" it. A new Connection does not: the cost is Database-wide.

THE FIX: one wrapper, so no call site changes. A parameterised string query is
prepared ONCE per (connection, query text) and the statement is reused. Values
still travel as parameters, so nothing about quoting or injection changes.

Safety, each measured before this was written:
  - two results from the same statement read independently, interleaved;
  - a statement prepared before an ALTER still executes after it — but any
    schema statement clears every cache anyway, so a plan never outlives the
    catalog it was bound against;
  - a statement that fails to prepare is not cached; the error raises exactly
    as before (the binder message, via the same RuntimeError);
  - (2026-10-14) a statement is prepared WITH the first call's parameters,
    as kuzu's own execute() prepares: prepared without them, a $param used
    only inside an EXISTS { } subquery was lost ("Parameter tree not found").

Executes of one cached statement are serialised by a per-connection lock: the
native execute binds the parameters INTO the statement object, so two threads
sharing a connection must not bind it at once. Kuzu already runs one query at a
time per connection, so the lock costs nothing that was not already queued.

Kuzu is end-of-life (the Ladybug move is the long-term answer); this is the
cheap structural fix until then. `install()` is idempotent.
"""
import os
import re
import sys
import threading
import warnings
from collections import OrderedDict

import kuzu
from kuzu.prepared_statement import PreparedStatement

_CAP = 4096            # distinct query texts kept per connection (LRU)
_DDL = re.compile(r"^\s*(ALTER|DROP|CREATE\s+(NODE|REL)\s+TABLE|CREATE\s+REL\s+TABLE\s+GROUP)\b",
                  re.IGNORECASE)
_LOC_WRITE_KW = re.compile(r"\b(CREATE|SET|DELETE|MERGE|REMOVE|DROP|ALTER|COPY|ROLLBACK)\b", re.IGNORECASE)
_LOC_BLOB_TOK = re.compile(r"LocationNode|\.blob\b|\btype\b|DELETE|ROLLBACK|CONTAINS|CONNECTS_TO", re.IGNORECASE)
_LOC_TOPO_FORCE = re.compile(r"\b(?:CONTAINS|ROLLBACK|COPY|DROP|ALTER)\b|\bDETACH\s+DELETE\b|\.type\b", re.IGNORECASE)
_LOC_TOPO_CM = re.compile(r"\b(?:CREATE|MERGE)\b", re.IGNORECASE)
_LOC_TOPO_DEL_KW = re.compile(r"\bDELETE\b", re.IGNORECASE)
_LOC_TOPO_DEL = re.compile(r"\bDELETE\s+([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)*)\s*;?\s*$", re.IGNORECASE)
_LOC_TOPO_RBIND = re.compile(r"\[\s*([a-zA-Z_]\w*)\s*:\s*([a-zA-Z_]\w*)\s*(?=[{\]*])")
_LOC_TOPO_NBIND = re.compile(r"\(\s*([a-zA-Z_]\w*)\s*(?=[:{)])")
_LOC_TOPO_WITH = re.compile(r"\bWITH\b", re.IGNORECASE)
_gen = [0]             # bumped by any schema statement; caches older than it are dropped
_loc_blob_gen = [0]    # bumped on LocationNode/.blob/type/DELETE/ROLLBACK/CONTAINS/CONNECTS_TO writes (+ DDL via loc_blob_gen())
_loc_topo_gen = [0]    # bumped on CONTAINS/LocationNode node/type/DETACH DELETE/ROLLBACK writes (+ DDL)
_gen_lock = threading.Lock()
_installed = [False]
# db/pass_memo.py's invalidation hook, set only while a daily pass runs (None = off): called with
# (query, parameters) before and after every execute so a write drops the memo entries it could change.
_memo_hook = [None]


def loc_blob_gen():
    return _loc_blob_gen[0] + _gen[0]


def loc_topo_gen():
    return _loc_topo_gen[0] + _gen[0]


def in_transaction(conn):
    c = conn.__dict__.get("_sov_stmt_cache") if conn is not None else None
    return bool(c is not None and c.tx is not None)


def _bumps_loc_topo_write(query):
    if _LOC_TOPO_FORCE.search(query):
        return True
    m = _LOC_TOPO_CM.search(query)
    if m and "locationnode" in query[m.start():].lower():
        return True
    if _LOC_TOPO_DEL_KW.search(query):
        dm = _LOC_TOPO_DEL.search(query)
        if not dm or len(_LOC_TOPO_DEL_KW.findall(query)) != 1 or _LOC_TOPO_WITH.search(query):
            return True
        rb = {v for v, _ in _LOC_TOPO_RBIND.findall(query)}
        nb = set(_LOC_TOPO_NBIND.findall(query))
        if any(v not in rb or v in nb for v in (s.strip() for s in dm.group(1).split(","))):
            return True
    return False
_orig_execute = kuzu.Connection.execute
_orig_db_init = kuzu.Database.__init__
_orig_conn_init = kuzu.Connection.__init__
_orig_conn_close = kuzu.Connection.close
_thread_warned = [False]


class _Cache:
    __slots__ = ("lock", "stmts", "gen", "cv", "tx", "fg", "fg_at", "fg_cv")

    def __init__(self):
        self.lock = threading.RLock()
        self.stmts = OrderedDict()
        self.gen = _gen[0]
        self.cv = threading.Condition(self.lock)   # a gate waiter sleeps with the lock let go
        self.tx = None                             # the Thread whose BEGIN..COMMIT is open
        self.fg = 0                                # foreground executes in flight (_step_aside)
        self.fg_at = 0.0                           # when the last one ended (monotonic)
        self.fg_cv = threading.Condition(threading.Lock())   # guards fg/fg_at; never under .lock


def _cache_of(conn):
    c = conn.__dict__.get("_sov_stmt_cache")
    if c is None:
        with _gen_lock:
            c = conn.__dict__.get("_sov_stmt_cache")
            if c is None:
                c = _Cache()
                conn.__dict__["_sov_stmt_cache"] = c
                if not os.environ.get("SOVEREIGN_KUZU_AUTO_CHECKPOINT"):
                    try:
                        _orig_execute(conn, "CALL auto_checkpoint=false")
                    except Exception:
                        pass
    return c


def _db_init(self, *args, **kwargs):
    # Kuzu 0.11.3's in-process auto-checkpoint (default checkpoint_threshold =
    # 16 MB WAL) leaves open in-memory RelTable/NodeTable state inconsistent
    # after checkpointing, crashing subsequent relationship scans natively with
    # 0xC0000005 (_kuzu+0x565f77; seen in wild_menu_probe at 16.8 MB WAL and in
    # the war/finance decade right after each 16 MB auto-checkpoint). Checkpoints
    # are instead run explicitly right before closing/reopening the Database
    # (worlds_api.reopen_active_world, world_manager.checkpoint_now).
    # SOVEREIGN_KUZU_AUTO_CHECKPOINT=1 restores Kuzu's default (here and in
    # _cache_of) to reproduce the crash; SOVEREIGN_KUZU_CHECKPOINT_THRESHOLD
    # (bytes) then lowers the 16 MB trigger so a short run reaches it.
    if not os.environ.get("SOVEREIGN_KUZU_AUTO_CHECKPOINT"):
        kwargs.setdefault("auto_checkpoint", False)
    elif os.environ.get("SOVEREIGN_KUZU_CHECKPOINT_THRESHOLD"):
        kwargs.setdefault("checkpoint_threshold",
                          int(os.environ["SOVEREIGN_KUZU_CHECKPOINT_THRESHOLD"]))
    return _orig_db_init(self, *args, **kwargs)


# Kuzu fans every query over all cores; daily passes run thousands of ~1 ms
# queries where thread hand-off costs more than work. Capping query threads
# via SOVEREIGN_KUZU_THREADS (default 2) measured 13-15% faster per game-day.
def _conn_init(self, *args, **kwargs):
    _orig_conn_init(self, *args, **kwargs)
    try:
        n = int(os.environ.get("SOVEREIGN_KUZU_THREADS", "2"))
        if n > 0:
            self.set_max_threads_for_exec(n)
    except Exception as ex:
        if not _thread_warned[0]:
            _thread_warned[0] = True
            print(f"[kuzu_stmt_cache] set_max_threads_for_exec failed: {ex}", file=sys.stderr)


def _conn_close(self, *args, **kwargs):
    self.__dict__.pop("_sov_loc_tree", None)
    cache = self.__dict__.pop("_sov_stmt_cache", None)
    if cache is not None:
        with cache.lock:
            cache.stmts.clear()
    return _orig_conn_close(self, *args, **kwargs)


def _execute(self, query, parameters=None):
    hook = _memo_hook[0]
    if hook is None:
        try:
            return _execute_inner(self, query, parameters)
        finally:
            h2 = _memo_hook[0]
            if h2 is not None:
                h2(query, parameters)
    wrote = hook(query, parameters)
    try:
        return _execute_inner(self, query, parameters)
    finally:
        if wrote:
            hook(query, parameters)


# THE DAY PASSES RUN BESIDE THE PLAYER'S REQUESTS (bugs-1121b A, bugs/triaged/20261120-220803-...:
# "Sit here" stalled ~16 s on Day 1's passes, so they moved to a background thread). Two rules
# keep their writes whole on the ONE shared connection:
#   * EVERY execute takes the connection's lock (unparameterised ones and BEGIN/COMMIT too), so no
#     two threads are ever inside native Connection state at once. It is a LEAF lock: held for the
#     one native call only, nothing else is ever acquired under it.
#   * On EVERY thread (bugs-1121b A2, review N1: the pass's queries could land inside a request's
#     finance _atomic or death_engine.kill) a BEGIN TRANSACTION makes that thread the connection's
#     transaction OWNER until its COMMIT/ROLLBACK, and every other thread's execute waits at the
#     gate (_tx_gate), so no query lands INSIDE another thread's transaction (a DDL there would
#     auto-commit it, a failed query roll it back - world_doctors.py:158-178). A gate waiter
#     sleeps on the Condition with the lock let go: the lock itself stays a leaf.
#     LOCK ORDER: [world_manager.writing ->] tick_engine.kuzu_guard -> the gate -> this lock. So a
#     body between BEGIN and COMMIT must not TAKE a lock another thread may hold while it queries
#     (kuzu_guard, idle_engine._PUMP_LOCK, death_engine._DEATH_LOCK, world_api._generation_lock,
#     open_country._MINT_LOCK): it takes it BEFORE the BEGIN, as kill takes _DEATH_LOCK (and
#     forget's _PUMP_LOCK comes after its COMMIT). SAFETY RELEASE: a dead owner is dropped at once,
#     and a wait past _TX_WAIT_S (a body that broke the rule, or a transaction never closed) is
#     logged and goes ahead - a stall, never a hang. tick_engine opens the gate of what a pass
#     step left open (release_transactions) at the step's end.
_TX_BEGIN = re.compile(r"^\s*BEGIN\b", re.IGNORECASE)
_TX_END = re.compile(r"^\s*(COMMIT|ROLLBACK)\b", re.IGNORECASE)
_NOCACHE = re.compile(
    r"^\s*(?:(?:COPY|CHECKPOINT|FORCE|INSTALL|LOAD|IMPORT|EXPORT|ATTACH|DETACH)\b"
    r"|CALL\s+[a-zA-Z_]\w*\s*=)",
    re.IGNORECASE,
)
_ZERO_PARAM_READ = re.compile(r"^\s*(?:MATCH|OPTIONAL\s+MATCH|CALL)\b", re.IGNORECASE)
_tx_tls = threading.local()      # .hold: bookkeeping only (A2); .held: [_Cache] this thread owns
_TX_WAIT_S = 10.0                # the safety release; a legitimate transaction takes milliseconds


def _tx_gate(cache):
    """HOLDING cache.lock: wait while another thread's transaction is open on this connection."""
    me = threading.current_thread()
    if cache.tx is None or cache.tx is me:
        return
    import time
    end = time.monotonic() + _TX_WAIT_S
    while cache.tx is not None and cache.tx is not me:
        owner = cache.tx
        if not owner.is_alive() or time.monotonic() >= end:
            print(f"[kuzu_stmt_cache] failed: thread '{owner.name}' held a transaction open "
                  f"({'it died' if not owner.is_alive() else f'{_TX_WAIT_S:.0f}s'}); going ahead")
            cache.tx = None
            cache.cv.notify_all()
            return
        cache.cv.wait(timeout=0.25)


def _tx_done(cache):
    """HOLDING cache.lock: this thread's transaction on `cache` is over."""
    held = getattr(_tx_tls, "held", None)
    if held and cache in held:
        held.remove(cache)
    if cache.tx is threading.current_thread():
        cache.tx = None
        cache.cv.notify_all()


def hold_transactions(on):
    """Bookkeeping only since bugs-1121b A2 (every thread's transactions gate the connection);
    kept for tick_engine.run_day_passes. Returns the previous value."""
    prev = getattr(_tx_tls, "hold", False)
    _tx_tls.hold = bool(on)
    return prev


def release_transactions():
    """Open the gate of every transaction this thread still owns (a step that never committed).
    Returns how many there were."""
    held = getattr(_tx_tls, "held", None) or []
    n = 0
    while held:
        cache = held[-1]
        with cache.lock:
            n += cache.tx is threading.current_thread()
            _tx_done(cache)
    return n


# FOREGROUND FIRST (afk-1129 WP-SLIDES, bug 20261125-180309 "these slides now load so much
# slower"): since 11-25 the opening January strike runs on the day-pass worker BEHIND the intro
# slides (that fixed a 15-70 s first-click stall; keep it there). It runs thousands of statements
# back to back on the shared connection, and cache.lock is not fair: a slide's dossier / room /
# tree read queued behind it for 10-45 s (slow_requests.log: the request threads all parked at
# `with cache.lock`). So a thread marked LOW (set_low_priority; tick_engine._dp_worker marks the
# worker) steps aside BEFORE it takes cache.lock while another thread's execute on the same
# connection is in flight or ended under _FG_GRACE_S ago - between statements only, never inside
# a transaction (cache.tx set, or any transaction it owns: _tx_tls.held), and it lets go of
# nothing: it holds no cache.lock at that point, and kuzu_guard / the write section stay held, so
# the lock order ([writing ->] kuzu_guard -> gate -> cache.lock) and 21b92ee7's rule (no yield of
# the guard inside finance_engine._run_month) are untouched. Bounded, never starved: one
# step-aside waits at most _LOW_WAIT_MAX_S; when it runs out (a foreground stream that never
# pauses) the low thread runs _LOW_RUN_S without stepping aside, so it keeps at least
# _LOW_RUN_S / (_LOW_RUN_S + _LOW_WAIT_MAX_S) of the connection. With no foreground execute
# about it costs one small lock and two reads per statement.
_bg_tls = threading.local()      # .low: steps aside for foreground executes; .free_until: not now
_low_threads = [0]               # threads marked low; 0 = no bookkeeping on any execute
_FG_GRACE_S = 0.015              # a reader's next statement comes within this (its Python between)
_LOW_WAIT_MAX_S = 0.15           # the longest a low thread steps aside at once
_LOW_RUN_S = 0.05                # ...then it runs this long unhindered (a share, never starved)
_LOW_POLL_S = 0.005


def set_low_priority(on):
    """Mark (or unmark) the CALLING thread low priority: its executes step aside for every other
    thread's on the same connection (see FOREGROUND FIRST). Returns the previous value."""
    prev = bool(getattr(_bg_tls, "low", False))
    on = bool(on)
    if on != prev:
        with _gen_lock:
            _low_threads[0] += 1 if on else -1
        _bg_tls.low = on
    return prev


def _step_aside(cache):
    """A LOW thread, holding NO cache.lock, before its statement: wait while a foreground execute
    on this connection is in flight or just ended (bounded by _LOW_WAIT_MAX_S, then _LOW_RUN_S
    free)."""
    if cache.tx is not None or getattr(_tx_tls, "held", None):
        return                         # inside a transaction: never stall it (nor another's gate)
    import time
    now = time.monotonic()
    if now < getattr(_bg_tls, "free_until", 0.0):
        return
    with cache.fg_cv:
        end = now + _LOW_WAIT_MAX_S
        while cache.fg or now - cache.fg_at < _FG_GRACE_S:
            if now >= end:
                _bg_tls.free_until = now + _LOW_RUN_S     # its share: never starved
                return
            cache.fg_cv.wait(min(_LOW_POLL_S, end - now))
            now = time.monotonic()


def _fg_enter(conn):
    """An execute begins while some thread is marked low. A low thread steps aside here (-> None);
    any other is counted as foreground (-> its cache, for _fg_leave). None when nobody is marked."""
    if not _low_threads[0]:
        return None
    cache = _cache_of(conn)
    if getattr(_bg_tls, "low", False):
        _step_aside(cache)
        return None
    with cache.fg_cv:
        cache.fg += 1
    return cache


def _fg_leave(cache):
    import time
    with cache.fg_cv:
        cache.fg -= 1
        cache.fg_at = time.monotonic()
        cache.fg_cv.notify_all()


def _execute_inner(self, query, parameters=None):
    """The gated execute, and one more safety release (orchestrator, bugs-1121b A2 review): Kuzu
    rolls a transaction back itself when a statement inside it fails (world_doctors.py:158-178),
    and a caller that catches that error and never sends COMMIT/ROLLBACK would leave every other
    thread waiting out the 10 s gate. So a failed statement on the owning thread ends its
    ownership: the transaction is already gone. (The FOREGROUND FIRST step-aside comes first.)"""
    fg = _fg_enter(self)
    is_str = isinstance(query, str)
    is_write = (not is_str) or bool(_LOC_WRITE_KW.search(query))
    bump_loc = (not is_str) or (is_write and bool(_LOC_BLOB_TOK.search(query)))
    bump_topo = (not is_str) or (is_write and _bumps_loc_topo_write(query))
    if bump_topo:
        with _gen_lock:
            _loc_topo_gen[0] += 1
    try:
        return _execute_gated(self, query, parameters)
    except BaseException:
        auto_rb = False
        if not (is_str and _TX_BEGIN.match(query)):
            cache = _cache_of(self)
            with cache.lock:
                if cache.tx is threading.current_thread():
                    _tx_done(cache)
                    auto_rb = True
            if not auto_rb and is_str and _TX_END.match(query):
                auto_rb = True
        if auto_rb:
            bump_loc = bump_topo = True
            hook = _memo_hook[0]
            if hook is not None:
                hook("ROLLBACK")
        raise
    finally:
        if bump_loc or bump_topo:
            with _gen_lock:
                if bump_loc:
                    _loc_blob_gen[0] += 1
                if bump_topo:
                    _loc_topo_gen[0] += 1
        if fg is not None:
            _fg_leave(fg)


def _execute_gated(self, query, parameters=None):
    if isinstance(query, str) and _DDL.match(query):
        cache = _cache_of(self)
        with cache.lock:
            _tx_gate(cache)
            res = _orig_execute(self, query, parameters)
        with _gen_lock:
            _gen[0] += 1
        return res
    has_params = bool(parameters)
    if (not isinstance(query, str)
            or (parameters is not None and not isinstance(parameters, dict))
            or _TX_BEGIN.match(query) or _TX_END.match(query) or _NOCACHE.match(query)
            or (not has_params and (not _ZERO_PARAM_READ.match(query)
                                    or _LOC_WRITE_KW.search(query)))):
        cache = _cache_of(self)
        with cache.lock:
            _tx_gate(cache)
            if isinstance(query, str) and _TX_BEGIN.match(query):
                res = _orig_execute(self, query, parameters)     # a failed BEGIN owns nothing
                cache.tx = threading.current_thread()
                held = _tx_tls.__dict__.setdefault("held", [])
                if cache not in held:
                    held.append(cache)
                return res
            if isinstance(query, str) and _TX_END.match(query):
                try:
                    return _orig_execute(self, query, parameters)
                finally:
                    _tx_done(cache)
            return _orig_execute(self, query, parameters)
    cache = _cache_of(self)
    with cache.lock:
        _tx_gate(cache)
        if cache.gen != _gen[0]:
            cache.stmts.clear()
            cache.gen = _gen[0]
        ps = cache.stmts.get(query)
        if ps is None:
            self.init_connection()
            # PREPARE WITH THE PARAMETERS, as kuzu's own execute() does. A
            # statement prepared without them loses any $param that appears
            # ONLY inside an EXISTS { } subquery: every later execute threw
            # "Parameter tree not found" (met_wire_probe, 2026-10-14), while
            # the direct path ran fine. Reuse with other values afterwards
            # matched the direct path in every case measured (an empty list
            # then a full one, None then a string, an int then None).
            # Zero-param non-DDL/non-TX queries use self.prepare(query) (0 MB
            # leak, 1.03-1.28x faster on Kuzu 0.11.3).
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                ps = PreparedStatement(self, query, parameters) if has_params else self.prepare(query)
            if not ps.is_success():
                # Not cached: the original path raises the binder error.
                return _orig_execute(self, query, parameters)
            res = _orig_execute(self, ps, parameters) if has_params else _orig_execute(self, ps)
            cache.stmts[query] = ps
            if len(cache.stmts) > _CAP:
                cache.stmts.popitem(last=False)
            return res
        cache.stmts.move_to_end(query)
        return _orig_execute(self, ps, parameters) if has_params else _orig_execute(self, ps)


def install():
    if _installed[0] or getattr(kuzu, "_sovereign_stmt_cache_installed", False):
        return
    _installed[0] = True
    kuzu._sovereign_stmt_cache_installed = True
    kuzu.Database.__init__ = _db_init
    kuzu.Connection.execute = _execute
    kuzu.Connection.__init__ = _conn_init
    kuzu.Connection.close = _conn_close
