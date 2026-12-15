"""Pass-scoped read memo — one helper for the daily pass (perf plan phase 2, 2026-10-25).

WHY: one daily pass asks fort_of / _fort_resident_ids / kin._ids / close_kin_set for the same
souls hundreds of times; Kuzu is ~88% of the pass's wall time (measured 10-25: 154 s of 175 s over
45 sim days), so the same answer re-read between two writes is the cheapest thing to remove.

THE RULES (each one is a way a cached answer shows the player a dead man at the table):

  * OFF outside a daily pass. `begin_pass()` is called by tick_engine.run_day_passes and
    `end_pass()` in its `finally`; a live request (a room, a parley, a dossier) never sees the
    memo. While a pass runs the memo answers ONLY the thread that runs the pass: a request on
    another thread passes straight through to Kuzu.
  * OFF unless kuzu_stmt_cache is installed. Invalidation rides its `Connection.execute`
    wrapper; without it nothing would ever invalidate, so `begin_pass()` refuses.
  * INVALIDATED BY THE QUERY TEXT, not by call sites. Every query that goes through
    Connection.execute and contains a write keyword (CREATE / SET / DELETE / MERGE / REMOVE /
    DROP / ALTER / COPY / BEGIN / COMMIT / ROLLBACK / CHECKPOINT / ...) is looked at BEFORE and
    AFTER it runs. A memoised reader declares the tokens it depends on (`deps`, a regex: a
    relationship type, a property name); a write whose text matches drops that reader's entries.
    A property or relationship type cannot be written without being named in the text (Kuzu has
    no dynamic property names), so no write site has to remember to call anything. Conservative
    cases clear EVERYTHING: a DETACH DELETE, a DELETE that names no relationship type (a node
    delete), a transaction statement (a ROLLBACK undoes writes the memo already saw), DDL, a
    non-string query (a prepared statement object - unknowable), and `clear()`.
  * A reader that cannot name every token it depends on is not memoised.
  * A store is dropped if ANY invalidation happened while the reader was computing (a write on
    another thread between the read and the store).
  * The caller gets a COPY of a set / list / dict, so a caller that mutates its result (sets are
    unioned and discarded from all over this codebase) never poisons the entry. Memoised
    readers must return flat containers of immutables, or immutables.
  * Exceptions are never cached.

The state lives in one process-wide namespace in sys.modules, so `db.pass_memo` and a bare
`pass_memo` import (a probe with backend/db on sys.path) are the SAME memo.

SOVEREIGN_PASS_MEMO=0 turns the whole thing off (for before/after comparison).
"""
import contextlib
import functools
import os
import re
import sys
import threading
import types


class _Scope:
    __slots__ = ("store", "keep")
    def __init__(self, store): self.store, self.keep = store, []


_S = sys.modules.get("__sov_pass_memo_state__")
if _S is None:
    _S = types.SimpleNamespace(
        scopes={},               # tid -> _Scope (active per-thread scopes)
        gen=0,                   # bumped by every invalidation
        lock=threading.RLock(),
        deps={},                 # kind -> compiled regex
        deps_labeled=set(),      # kinds whose deps reference Label.prop / _UNLABELED_.prop
        text_cache={},           # query text -> (is_write, clear_all, frozenset(kinds)); kinds registered
        inv_spec_cache={},       # query text -> targeted INVOLVED_IN CREATE spec or None
        text_kinds=0,            # number of kinds the text_cache was computed against
        stats={},                # kind -> [hits, misses, clears]
        want_stats=bool(os.environ.get("SOVEREIGN_PASS_MEMO_STATS")),
        clears_all=0,
    )
    sys.modules["__sov_pass_memo_state__"] = _S

_ENABLED = os.environ.get("SOVEREIGN_PASS_MEMO", "1") != "0"
_VERIFY = bool(os.environ.get("SOVEREIGN_PASS_MEMO_VERIFY"))

# Any of these words in a query makes it a (possible) write. Case-insensitive on purpose: a
# lower-case `set` must never slip past. A false positive (a string literal) costs one
# needless invalidation, never a stale read.
_WRITE = re.compile(
    r"\b(CREATE|SET|DELETE|MERGE|REMOVE|DROP|ALTER|COPY|BEGIN|COMMIT|ROLLBACK|CHECKPOINT|"
    r"INSTALL|LOAD|IMPORT|EXPORT|ATTACH|DETACH|CALL|FORCE|TRANSACTION)\b", re.IGNORECASE)
# `CALL table_info(...)` and `CALL <setting>=x` are reads/settings that cannot change data; a
# CALL that is not one of these is treated as a write.
_CALL_SAFE = re.compile(r"^\s*CALL\s+(table_info|show_tables|db_version|current_setting|"
                        r"auto_checkpoint|checkpoint_threshold|threads|timeout)\b", re.IGNORECASE)
_FIRST_WRITE = re.compile(r"\b(CREATE|SET|MERGE|REMOVE|DELETE|DROP|ALTER|COPY)\b", re.IGNORECASE)
_DELETE = re.compile(r"\bDELETE\b", re.IGNORECASE)
_NODE_DELETE = re.compile(r"\bDETACH\b", re.IGNORECASE)
_REL_TYPED = re.compile(r"\[\s*\w*\s*:\s*\w+")
# Standalone BEGIN / COMMIT undo nothing (each write inside the txn already fires _hook,
# and kuzu_stmt_cache._execute_inner fires _hook("ROLLBACK") on Kuzu auto-rollback).
_TX_PASS = re.compile(
    r"^\s*(BEGIN(\s+TRANSACTION(\s+READ\s+(ONLY|WRITE))?)?|COMMIT)\s*;?\s*$",
    re.IGNORECASE,
)
# Leaf node labels whose incident rel tables are closed and known: deleting ONLY nodes
# explicitly bound to these labels invalidates only their labels + incident rels.
_LEAF_DELETE_DEPS = {
    "MemoryNode": "MemoryNode HAS_MEMORY ABOUT_CHARACTER OCCURRED_AT ASSOCIATED_DIALOGUE REFERS_TO_EVENT",
    "EventNode": "EventNode REFERS_TO_EVENT CONNECTED_TO_EVENT",
    "LedgerNode": "LedgerNode",
    "ItemNode": "ItemNode OWNS_ITEM ITEM_AT",
    "Deed": "Deed INVOLVED_IN KNOWS_DEED ALLEGED_IN",
}
_DELETE_CLAUSE = re.compile(
    r"\b(?:DETACH\s+)?DELETE\s+([a-zA-Z_]\w*(?:\s*,\s*[a-zA-Z_]\w*)*)\s*;?\s*$",
    re.IGNORECASE,
)
_NODE_BIND = re.compile(r"\(\s*([a-zA-Z_]\w*)\s*:\s*([a-zA-Z_]\w*)\s*(?=[{)])")
_MULTI_LABEL = re.compile(r"\(\s*[a-zA-Z_]\w*\s*:\s*[a-zA-Z_]\w*\s*[:|]")
_WITH_CLAUSE = re.compile(r"\bWITH\b", re.IGNORECASE)
_OTHER_WRITE = re.compile(r"\b(CREATE|SET|MERGE|REMOVE|DROP|ALTER|COPY)\b", re.IGNORECASE)
_REL_BIND = re.compile(r"\[\s*([a-zA-Z_]\w*)\s*:\s*([a-zA-Z_]\w*)\s*(?=[{\]*])")
_SET_PROP = re.compile(r"\b([a-zA-Z_]\w*)\.([a-zA-Z_]\w*)\s*=")
_WANTS_SET_LABELS = re.compile(r"_UNLABELED_|[A-Z][a-zA-Z0-9_]*\s*(?:\)|\|[^)]*\))?\s*\\\.")
_INV_BAD = re.compile(r"\b(SET|DELETE|MERGE|REMOVE|DROP|ALTER|COPY|WITH)\b", re.IGNORECASE)
_INV_EDGE = re.compile(
    r"\bCREATE\s*\(\s*\w+\s*\)\s*-\s*\[\s*(?:\w*\s*)?:\s*INVOLVED_IN\b[^\]]*\]\s*->\s*\(\s*(\w+)\s*\)\s*;?\s*$",
    re.IGNORECASE)
_UNWIND_RX = re.compile(r"\bUNWIND\s+\$(\w+)\s+AS\s+(\w+)\b", re.IGNORECASE)
_MISS = object()


def _involved_dids(query, params):
    if not isinstance(query, str) or not isinstance(params, dict):
        return None
    cache = _S.__dict__.setdefault("inv_spec_cache", {})
    spec = cache.get(query, _MISS)
    if spec is _MISS:
        spec = None
        m = (_INV_EDGE.search(query) if not _INV_BAD.search(query)
             and len(re.findall(r"\bCREATE\b", query, re.IGNORECASE)) == 1 else None)
        if m:
            head = query[:m.start()]
            dm = re.search(rf"\(\s*{re.escape(m.group(1))}(?:\s*:\s*Deed)?\s*\{{\s*id\s*:\s*(?:\$(\w+)|(\w+)\.(d|did))\s*\}}\s*\)", head)
            if dm and dm.group(1):
                spec = ("p", dm.group(1))
            elif dm:
                um = _UNWIND_RX.search(head)
                if um and um.group(2) == dm.group(2):
                    spec = ("u", um.group(1), dm.group(3))
        if len(cache) < 20000:
            cache[query] = spec
    if not spec:
        return None
    if spec[0] == "p":
        v = params.get(spec[1])
        return {v} if isinstance(v, str) and v else None
    rows = params.get(spec[1])
    if not isinstance(rows, (list, tuple)):
        return None
    vals = [r.get(spec[2]) if isinstance(r, dict) else None for r in rows]
    return set(vals) if all(isinstance(v, str) and v for v in vals) else None


def _leaf_delete_tokens(text):
    if _WITH_CLAUSE.search(text) or _MULTI_LABEL.search(text) or len(_DELETE.findall(text)) != 1:
        return None
    m = _DELETE_CLAUSE.search(text)
    if not m:
        return None
    if len(_NODE_DELETE.findall(text)) > (1 if "detach" in m.group(0).lower() else 0):
        return None
    bindings = {}
    for var, lbl in _NODE_BIND.findall(text):
        bindings.setdefault(var, set()).add(lbl)
    tokens = []
    for var in (v.strip() for v in m.group(1).split(",")):
        lbls = bindings.get(var)
        if not lbls or not lbls.issubset(_LEAF_DELETE_DEPS):
            return None
        for lbl in lbls:
            tokens.append(_LEAF_DELETE_DEPS[lbl])
    return " ".join(tokens)


_MULTI_REL = re.compile(r"\[\s*[a-zA-Z_]\w*\s*:\s*[a-zA-Z_]\w*\s*[:|]")


def _rel_delete_tokens(text):
    """Pure typed-rel DELETE -> only the deleted rel type(s) (keeps endpoint labels out of `part`)."""
    if _WITH_CLAUSE.search(text) or _MULTI_REL.search(text) or _NODE_DELETE.search(text) or len(_DELETE.findall(text)) != 1:
        return None
    m = _DELETE_CLAUSE.search(text)
    if not m:
        return None
    bindings, node_vars, tokens = {}, {v for v, _ in _NODE_BIND.findall(text)}, []
    for var, rel in _REL_BIND.findall(text):
        bindings.setdefault(var, set()).add(rel)
    for var in (v.strip() for v in m.group(1).split(",")):
        rels = bindings.get(var)
        if not rels or var in node_vars or re.search(rf"\(\s*{re.escape(var)}\s*(?:[:{{)])", text):
            return None
        tokens.extend(sorted(rels))
    return " ".join(tokens) if tokens else None


# `type` and `tier` are words every node's CREATE map carries (an EventNode's type, a WarNode's
# tier...), so a bare \btype\b in a deps regex would drop a location reader on every event
# written. In `deps`, the tokens \btype\b and \btier\b therefore mean "a location's type" and
# "a title's tier": a SET of that property, or a LocationNode / TitleNode CREATE map naming it.
_LOC_TYPE = r"\.type\b|LocationNode\s*\{[^}]*\btype\b"
_TITLE_TIER = r"\.tier\b|TitleNode\s*\{[^}]*\btier\b"


def register(kind, deps):
    """Declare a memoised reader's kind and the tokens (a regex) that invalidate it."""
    wants_lbl = bool(_WANTS_SET_LABELS.search(deps))
    deps = deps.replace(r"\btype\b", _LOC_TYPE).replace(r"\btier\b", _TITLE_TIER)
    rx = re.compile(deps, re.IGNORECASE)
    with _S.lock:
        _S.deps[kind] = rx
        dl = _S.__dict__.setdefault("deps_labeled", set())
        (dl.add if wants_lbl else dl.discard)(kind)
        for sc in _S.scopes.values():
            sc.store.setdefault(kind, {})
        _S.stats.setdefault(kind, [0, 0, 0])
        _S.text_cache.clear()


def _classify(text):
    """(is_write, clear_all, kinds) for a query text, cached per text. Under the lock: the hook
    classifies on EVERY thread's execute (the forge's painter beside its opening strike), while
    a lazy import inside the pass may register() a kind and clear the cache; unlocked, a
    classification computed against the old kinds could be stored after that clear, and a
    write would never again drop the new kind's entries."""
    with _S.lock:
        return _classify_locked(text)


def _classify_locked(text):
    hit = _S.text_cache.get(text)
    if hit is not None:
        return hit
    if not _WRITE.search(text) or _TX_PASS.match(text):
        res = (False, False, frozenset())
    elif _CALL_SAFE.match(text) and not re.search(
            r"\b(CREATE|SET|DELETE|MERGE|REMOVE|DROP|ALTER|COPY)\b", text, re.IGNORECASE):
        res = (False, False, frozenset())
    else:
        up = text
        is_del = bool(_DELETE.search(up))
        need_node_del = bool(_NODE_DELETE.search(up) or (is_del and not _REL_TYPED.search(up)))
        leaf_toks = _leaf_delete_tokens(up) if need_node_del else None
        clear_all = bool(
            (need_node_del and leaf_toks is None)
            or re.match(r"\s*(ALTER|DROP|CREATE\s+(NODE|REL)|COPY|ROLLBACK|CHECKPOINT|"
                        r"INSTALL|LOAD|IMPORT|EXPORT|ATTACH|CALL)\b", up, re.IGNORECASE))
        # What a write CHANGES is named from its first write keyword on (a SET's properties, a
        # CREATE's labels and relationship types); a MATCH ... WHERE t.tier = 'Count' ahead of it
        # only reads. A DELETE names its relationship type in the MATCH, so it is read whole
        # (except a pure leaf-node delete, whose affected tokens are its label + incident edges).
        rel_toks = (_rel_delete_tokens(up)
                    if (is_del and not need_node_del and not clear_all and not _OTHER_WRITE.search(up)) else None)
        if leaf_toks is not None and not _OTHER_WRITE.search(up):
            part = leaf_toks
        elif rel_toks is not None:
            part = rel_toks
        else:
            m = _FIRST_WRITE.search(up)
            part = up if (is_del or m is None) else up[m.start():]
            if leaf_toks:
                part = part + " " + leaf_toks
        part_labeled = part
        ms = re.search(r"\bSET\b", part, re.IGNORECASE)
        if ms:
            bindings = {}
            if not _WITH_CLAUSE.search(up) and not _MULTI_LABEL.search(up):
                for var, lbl in _NODE_BIND.findall(up) + _REL_BIND.findall(up):
                    bindings.setdefault(var, set()).add(lbl)
            toks = [f"{lbl or '_UNLABELED_'}.{prop}" for var, prop in _SET_PROP.findall(part[ms.start():])
                    for lbl in (bindings.get(var) or (None,))]
            if toks:
                part_labeled = part + " " + " ".join(toks)
        dl = _S.__dict__.get("deps_labeled") or ()
        kinds = frozenset(k for k, rx in _S.deps.items() if rx.search(part_labeled if k in dl else part))
        res = (True, clear_all, kinds)
    if len(_S.text_cache) < 20000:
        _S.text_cache[text] = res
    return res


def _hook(query, params=None):
    """Called by kuzu_stmt_cache._execute before AND after every execute while any scope runs."""
    if not isinstance(query, str):
        is_write, clear_all, kinds = True, True, ()
    else:
        is_write, clear_all, kinds = _classify(query)
    if not is_write:
        return False
    with _S.lock:
        _S.gen += 1
        if clear_all:
            _S.clears_all += 1
            cleared = set()
            for sc in _S.scopes.values():
                for kind, d in sc.store.items():
                    if d:
                        cleared.add(kind)
                        d.clear()
            for kind in cleared:
                _S.stats[kind][2] += 1
        else:
            inv_dids = _involved_dids(query, params) if "deeds.involved" in kinds else None
            for kind in kinds:
                hit = False
                for sc in _S.scopes.values():
                    d = sc.store.get(kind)
                    if not d:
                        continue
                    if kind == "deeds.involved" and inv_dids is not None:
                        drop = ([(id(c), (did,)) for c in sc.keep for did in inv_dids]
                                if len(sc.keep) < 64 else
                                [k for k in d if isinstance(k, tuple) and len(k) == 2
                                 and isinstance(k[1], tuple) and len(k[1]) == 1 and k[1][0] in inv_dids])
                        if sum(d.pop(k, _MISS) is not _MISS for k in drop):
                            hit = True
                        continue
                    hit = True
                    d.clear()
                if hit:
                    _S.stats[kind][2] += 1
                    if _S.want_stats:     # which write texts cost a kind its entries (perf tuning)
                        ct = _S.__dict__.setdefault("clear_texts", {})
                        key = (kind, " ".join(query.split())[:140])
                        ct[key] = ct.get(key, 0) + 1
    return True


def begin_pass():
    """Turn the memo on for the calling thread, empty. Returns True when it owns the scope."""
    if not _ENABLED:
        return False
    try:
        import kuzu_stmt_cache as _ksc
    except Exception:
        return False
    if not getattr(_ksc, "_installed", [False])[0] or not hasattr(_ksc, "_memo_hook"):
        return False
    tid = threading.get_ident()
    with _S.lock:
        if tid in _S.scopes:        # nested call on the same thread: stay as-is
            return False
        _ksc._memo_hook[0] = _hook
        _S.scopes[tid] = _Scope({k: {} for k in _S.deps})
    return True


def end_pass(owner=True):
    """Turn the calling thread's memo off and empty it. `owner` is begin_pass's return value."""
    if not owner:
        return
    try:
        import kuzu_stmt_cache as _ksc
    except Exception:
        _ksc = None
    tid = threading.get_ident()
    with _S.lock:
        sc = _S.scopes.pop(tid, None)
        if sc is not None:
            for d in sc.store.values():
                d.clear()
            sc.keep.clear()
        if not _S.scopes and _ksc is not None and hasattr(_ksc, "_memo_hook"):
            _ksc._memo_hook[0] = None


@contextlib.contextmanager
def request_scope():
    """Per-thread pass_memo scope for an HTTP request (nested calls are no-ops)."""
    tok = begin_pass()
    try:
        yield tok
    finally:
        end_pass(tok)


def clear():
    """Drop everything across all active scopes (for writes outside Connection.execute)."""
    with _S.lock:
        _S.gen += 1
        for sc in _S.scopes.values():
            for d in sc.store.values():
                d.clear()


def is_active():
    return threading.get_ident() in _S.scopes


def _dup(v):
    t = type(v)
    if t is set or t is list or t is dict:
        return t(v)
    return v


def memo(kind, deps, key=None):
    """Decorator for `fn(conn, *args)`. `deps`: regex of tokens whose appearance in a write
    invalidates this reader. `key(*args)`: optional hashable key (default: the args)."""
    register(kind, deps)

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(conn, *args):
            tid = threading.get_ident()
            sc = _S.scopes.get(tid)
            if sc is None:
                return fn(conn, *args)
            try:
                k = (id(conn), key(*args) if key else args)
                hash(k)
            except TypeError:
                return fn(conn, *args)
            d = sc.store.get(kind)
            if d is None:
                return fn(conn, *args)
            st = _S.stats[kind]
            try:
                v = d[k]
            except KeyError:
                pass
            else:
                st[0] += 1
                return _dup(v)
            st[1] += 1
            gen = _S.gen
            v = fn(conn, *args)
            with _S.lock:
                if _S.scopes.get(tid) is sc and _S.gen == gen:
                    if len(sc.keep) < 64 and not any(c is conn for c in sc.keep):
                        sc.keep.append(conn)
                    d[k] = _dup(v)
            return v
        wrapper.__wrapped_kind__ = kind
        return wrapper
    return deco


def verify_on():
    """SOVEREIGN_PASS_MEMO_VERIFY=1: snapshot-backed readers also run their legacy query path and
    compare (a perf-harness check; mismatches are counted in report() and printed)."""
    return _VERIFY


def mismatch(label, got, want):
    with _S.lock:
        _S.mismatches = getattr(_S, "mismatches", 0) + 1
        by = _S.__dict__.setdefault("mismatch_by", {})
        by[label] = by.get(label, 0) + 1
        cnt = by[label]
    if cnt <= 3:
        print(f"[pass_memo] MISMATCH {label}: memo={got!r} legacy={want!r}", file=sys.stderr, flush=True)


def snapshot(kind, deps):
    """Decorator for `fn(conn)` that builds a read-only index of the world (a few bulk queries).
    Inside an active thread scope the SAME object is returned until a write matching `deps` drops
    it (callers must not mutate it); outside a scope the wrapper returns None and the caller takes
    its ordinary per-query path."""
    register(kind, deps)

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(conn):
            tid = threading.get_ident()
            sc = _S.scopes.get(tid)
            if sc is None:
                return None
            d = sc.store.get(kind)
            if d is None:
                return None
            k = id(conn)
            st = _S.stats[kind]
            v = d.get(k)
            if v is not None:
                st[0] += 1
                return v
            st[1] += 1
            gen = _S.gen
            v = fn(conn)
            with _S.lock:
                if _S.scopes.get(tid) is sc and _S.gen == gen:
                    if len(sc.keep) < 64 and not any(c is conn for c in sc.keep):
                        sc.keep.append(conn)
                    d[k] = v
            return v
        return wrapper
    return deco


def report():
    """kind -> (hits, misses, clears); for the perf harness."""
    with _S.lock:
        return {k: tuple(v) for k, v in _S.stats.items()} | {
            "_clear_all": (_S.clears_all, 0, 0),
            "_mismatches": (getattr(_S, "mismatches", 0), 0, 0),
            "_mismatch_by": (dict(getattr(_S, "mismatch_by", {})), 0, 0),
            "_clear_texts": (dict(getattr(_S, "clear_texts", {})), 0, 0),
        }
