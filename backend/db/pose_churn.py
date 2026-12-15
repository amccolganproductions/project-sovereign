"""THE POST-TURN BODY STATE (bed-council BA1) - one ordered record of a turn's
held-pose churn, and every touched body as the books have it at the end.

Before this the wire carried two SCALAR slots, `pose_engaged` and
`pose_broken`, written by some thirty sites (the lord's chips, the reply's
acts, the fade) that each overwrote the last: a partner's `moved` bed pose was
dropped when her own `shift` followed his `lie` (bug 20261202-165200), and the
client ran every engage before every break whatever the order the deeds were
done in. Now the two places that MAKE a block (body_truth.broken_dict, and
the engage builders in bind_gate / handshake) note it here as they make it, in
the order the server did the deeds; a request door wraps itself in `ledger()`
and `seal()` puts on its payload

    body_state = {"churn": [{"engaged": {...}} | {"broken": {...}}, ...],
                  "bodies": {cid: {"pose": <wire pose>, "pose_with": <pose_of>}}}

`bodies` is read AFTER the whole request (the books' last word on each body a
churn touched), so the client applies the churn in order and then sets every
touched body to the book - one applier, whatever lane sent it. The scalar
slots stay on the wire unchanged for older readers.

Thread-local: only the request thread that opened a ledger records into it
(the idle engine's own threads never do). Each block is stamped once
(`churn`), so the same block met twice - the early SSE `act` event's `bind`
and the done payload's churn - is applied once by the client.
"""
import contextlib
import itertools
import threading

_TL = threading.local()
_SEQ = itertools.count(1)


def note(kind, block):
    """Record `block` ("engaged" | "broken") in this thread's open ledger,
    once. -> block (so a builder can wrap its assignment). Never raises."""
    try:
        led = getattr(_TL, "led", None)
        if led is None or not isinstance(block, dict) or block.get("churn"):
            return block
        block["churn"] = next(_SEQ)
        led.append({kind: block})
    except Exception as exc:
        print(f"[pose_churn] note skipped: {exc}")
    return block


@contextlib.contextmanager
def ledger():
    """Open this thread's ledger for a request (a nested door shares the
    outer one, which seals it). Yields the list (None when nested)."""
    if getattr(_TL, "led", None) is not None:
        yield None
        return
    _TL.led = []
    try:
        yield _TL.led
    finally:
        _TL.led = None


def cids_of(churn):
    """Every body a churn touched: partners, the bed deeds' movers, the
    partners a bind change brought along, and a break's re-set bodies."""
    out = []
    for step in churn or []:
        for block in step.values():
            if not isinstance(block, dict):
                continue
            ids = list(block.get("partners") or [])
            ids += [b.get("cid") for b in ([block.get("bed")] + list(block.get("beds") or []))
                    if isinstance(b, dict)]
            ids += [m.get("cid") for m in (block.get("moved") or []) if isinstance(m, dict)]
            ids += list((block.get("bodies") or {}).keys())
            out += [c for c in ids if c and c not in out]
    return out


def seal(conn, payload, churn):
    """Put the body state on a request's payload: on its `turn` when it has
    one (core/parley applies it where it says the turn), else on the payload.
    Nothing when the request churned nothing. Never raises."""
    try:
        if not churn or not isinstance(payload, dict):
            return payload
        from db import body_truth
        state = {"churn": list(churn),
                 "bodies": body_truth.post_bodies(conn, cids_of(churn))}
        holder = payload.get("turn") if isinstance(payload.get("turn"), dict) \
            else payload
        holder["body_state"] = state
    except Exception as exc:
        print(f"[pose_churn] seal skipped: {exc}")
    return payload


def snapshot(conn):
    """Non-destructive snapshot of the current thread's churn ledger for early
    SSE (`pre_turn`) without clearing `_TL.led` (#20)."""
    try:
        led = getattr(_TL, "led", None)
        if not led:
            return None
        from db import body_truth
        return {"churn": list(led),
                "bodies": body_truth.post_bodies(conn, cids_of(led))}
    except Exception as exc:
        print(f"[pose_churn] snapshot skipped: {exc}")
        return None


def sealed(conn_of):
    """Decorator for a request door: run it inside a ledger and seal its
    payload. `conn_of()` -> the live connection (read when sealing).
    functools.wraps keeps FastAPI's signature."""
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def _wrapped(*a, **kw):
            with ledger() as led:
                out = fn(*a, **kw)
                if led:
                    seal(conn_of(), out, led)
                return out
        return _wrapped
    return deco
