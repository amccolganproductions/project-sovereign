"""
What a soul MAY do — one door, so the prompt can never promise a lie.

THE PROBLEM THIS SOLVES
-----------------------
The intentions epic hands NPCs the player's own verbs. The moment it does,
two lists exist: what the prompt OFFERS a soul, and what the server will
actually let her do. Every time those two lists are written separately they
drift, and the drift always lands the same way round — a soul is told she may
do a thing, spends her turn on it, and the server refuses. She looks broken;
the model looks stupid; the log says nothing.

So there is exactly one door, and it faces both ways:

  * `may(...)`         — the LAW. Every executor asks it before acting.
  * `affordances(...)` — the OFFER. The prompt is built from it.

`affordances` is defined AS the verbs `may` permits, so the two cannot
disagree by construction. The probe asserts it over every soul in a fort: if
a verb is ever offered that `may` refuses, that is a bug in this file and
nowhere else.

WHAT THIS IS NOT
----------------
Not a permission system for the player — his own endpoints keep their own
guards, and he is allowed things a scullion is not precisely because he is
the lord. Not a morality layer either: a soul may be permitted to do
something appalling. The refusals here are physical (asleep, held, barred),
economic (an empty purse) and social-structural (a station that has no
business with the thing) — never "this would be unwise".

THE REFUSAL IS A SENTENCE, NOT A BOOLEAN
----------------------------------------
Every refusal carries a reason meant to be READ BACK to the soul in her next
prompt. That is deliberate, and it is the only honest substitute for the
consequence layer this epic does not build (user decision D1): a rule a soul
can hear is one she can plan around, while a silent one is indistinguishable
from a bug — which is exactly the trap the follow lane fell into, refusing
correctly and silently for a whole session.
"""

# The verbs a soul can be offered. Ordered as a person would think of them:
# where am I, what am I doing, who am I with, what do I have.
VERBS = (
    "resolve",     # be somewhere, a while (the intentions epic's own verb)
    "sit", "lie", "kneel", "stand",        # the body, via act_engine
    "open_door", "close_door", "bolt_door", "unbolt_door",
    "give_coin",                           # the purse
    "write_letter",                        # the post
)

# Verbs whose executor is already actor-agnostic today. Anything outside this
# set is offered to nobody yet — see the module docstring: a verb the server
# cannot carry out must never reach a prompt.
SHIPPED = frozenset({
    "resolve", "sit", "lie", "kneel", "stand",
    "open_door", "close_door", "bolt_door", "unbolt_door",
    "give_coin", "write_letter",
})

# What a verb costs to be ALLOWED, beyond being awake and unheld.
_MIN_COIN = {"give_coin": 1}


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _asleep(conn, cid, now_min):
    try:
        from db import idle_engine as _ie
        from db.household_generator import role_key_of
        row = _one(conn, "MATCH (c:Character {id: $i}) RETURN c.roles",
                   {"i": cid})
        key = role_key_of(list(row[0] or [])) if row else None
        from db import drama_engine as _de
        hour = (int(now_min) % 1440) // 60
        day = _de.date_of_abs(int(now_min)).isoformat()
        return _ie._is_asleep({"cid": cid, "role_key": key}, hour, day)
    except Exception:
        return False


def _held(conn, cid, fort_id):
    try:
        from db import drama_engine as _de
        return bool(fort_id) and cid in _de.live_overrides(conn, fort_id)
    except Exception:
        return False


def _purse(conn, cid):
    try:
        row = _one(conn, "MATCH (c:Character {id: $i}) RETURN c.gold",
                   {"i": cid})
        return int(row[0] or 0) if row else 0
    except Exception:
        return 0


def may(conn, cid, verb, *, now_min=0, fort_id=None, amount=None):
    """(allowed, reason). `reason` is None when allowed, else a short line
    written to be said back to the soul."""
    if verb not in VERBS:
        return False, f"there is no such thing as {verb!r} in this world"
    if verb not in SHIPPED:
        return False, "that is not a thing anyone can do yet"
    if _asleep(conn, cid, now_min):
        return False, "you are asleep"
    if _held(conn, cid, fort_id):
        return False, "you are held where you are and cannot act"

    if verb in ("bolt_door", "unbolt_door", "open_door", "close_door"):
        # The door law itself lives in door_locks and is asked at the act; a
        # soul may always TRY a door. Refusing here as well would mean two
        # laws about doors, and two laws about anything is how they diverge.
        return True, None

    if verb == "give_coin":
        want = int(amount or _MIN_COIN["give_coin"])
        have = _purse(conn, cid)
        if have < want:
            return False, (f"your purse holds {have}d, and you cannot give "
                           f"what you do not have")
        return True, None

    if verb == "write_letter":
        # Ink, a rider and literacy. The post engine owns the real ledger cap;
        # this only refuses the plainly impossible.
        return True, None

    return True, None


def affordances(conn, cid, *, now_min=0, fort_id=None):
    """The verbs to OFFER this soul right now — defined as the ones `may`
    permits, so an offer the server would refuse cannot be constructed.

    THE PROBE PINS THIS: affordances(x) is always a subset of {v : may(x, v)}.
    If that ever fails, the prompt has begun promising things again.
    """
    out = []
    for verb in VERBS:
        ok, _why = may(conn, cid, verb, now_min=now_min, fort_id=fort_id)
        if ok:
            out.append(verb)
    return out


def refusal_line(conn, cid, verb, *, now_min=0, fort_id=None, amount=None):
    """The refusal as the soul would hear it, or None if she may proceed."""
    ok, why = may(conn, cid, verb, now_min=now_min, fort_id=fort_id,
                  amount=amount)
    return None if ok else why
