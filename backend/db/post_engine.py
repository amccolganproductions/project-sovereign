"""The post engine — letters as real items, couriers as real feet.

A letter is an ItemNode (id prefix ltr_) whose blob carries the correspondence:
sender, recipient, body, intent, and a state machine the world advances:

    queued -> in_transit -> (queued at the far nook) -> delivered_hand
                                                     -> delivered_room -> collected
    delivered_hand | collected -> read -> replied | ignored

Because letters are ordinary items they inherit the whole physical layer for
free: they glint in rooms (ITEM_AT), ride in satchels (OWNS_ITEM), and can be
stolen under the same witness dice as any other token. A letter waiting in
the post nook IS interceptable — that is a feature, not a leak.

Two deterministic passes move the mail (drama_engine.on_tick pattern —
couriers are never league-gated, never LLM-gated):

  on_tick(conn, fort_id, locations, events_out)
      The player's bubble fort. Every couple of game hours a courier (or a
      deputy, when the couriers are all riding) walks a round: nook pickups,
      hand-deliveries by the schedule oracle, chamber drops for the absent,
      and the collect pass for letters left in chambers.

  daily_pass(conn, today_ord, events_out)
      The whole world, once per game day (cursor in GameState.post_state).
      Remote forts get their mail by bed-drop + next-day collection; letters
      bound elsewhere ride real auto journeys (kind post_run) with a rider
      off the origin's roster; the return rider carries the replies home.
      Courier deaths requeue their satchel at the origin.

The engine is STATELESS: every pass derives its work from letter blobs plus
the clock, so restarts and offline catch-up converge by construction. Only
per-process throttle timestamps live in module dicts (the _evidence_sweep
contract). Quantity is governed here and only here: create_letter is the
single choke point every non-player mint passes through.
"""
import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import json
import re
import zlib

from db import pass_memo

# ---------------------------------------------------------------------------
# Tuning knobs (the quantity ledger)
# ---------------------------------------------------------------------------

POST_ENABLED = True

BODY_MAX = 2500              # player letter body cap (chars): room to breathe - a letter is a
                             # slow conversation to roleplay in (user, 2026-11-03; was 600)
NPC_BODY_MAX = 2500          # NPC/LLM letter body cap (chars): the lord's own room (user,
                             # 2026-11-03: NPCs may write up to that limit too; was 800)
ROUND_GAP_MIN = 120          # bubble courier rounds at most every 2 game hours
ROUND_HOURS = (8, 19)        # rounds walk between 08:00 and 19:00
ROUND_BATCH = 4              # letters moved per round, at most
REPLY_DELAY_MIN = 180        # an NPC sits to answer ~3h after the letter lands
REPLY_JITTER_MIN = 120

ACTIVE_LETTER_CAP = 40       # non-terminal letters world-wide; NPC mints defer
DRAMA_PER_FORT_PER_DAY = 1   # drama-engine letters
DRAMA_ACTIVE_CAP = 3         # active drama letters world-wide
IDLE_PER_FORT_PER_DAY = 1    # spontaneous idle-engine letters
IDLE_PER_WORLD_PER_DAY = 4
REMOTE_REPLY_JOBS_PER_DAY = 3  # background LLM replies for non-bubble souls
REMOTE_REPLY_JOBS_PER_SPAN_DAY = 12  # a span's day step: a fortnight's castle mail still gets answered
REMOTE_REPLY_OVERDUE_MIN = 720  # past 12h overdue the understudy writes it

MAX_RIDERS_WORLD = 4         # concurrent post_run journeys, world-wide
# purloined = stolen off its road by someone it wasn't addressed to; the
# post is done with it, whatever its thief does next. lost = a plot letter
# the road swallowed (plot_schemes.check_plot_mail_road_hazard): never
# delivered, never read, never answered - and no longer an active letter.
TERMINAL_STATES = ("read", "replied", "ignored", "purloined", "lost")

# Roles that may stand in for a riding courier on the local round, in order.
DEPUTY_ROLES = ("porter", "groom", "hall_servant", "guard")

# Post nook preference cascade — first room that exists wins. Works for both
# forts (counting/gatehouse/great_hall) and settlements (post_hall, else the
# inn's common room via the structure-name fallback below).
NOOK_ROLES = ("post_hall", "counting", "gatehouse", "great_hall")

_route_engine = None

# ---------------------------------------------------------------------------
# Schema & config
# ---------------------------------------------------------------------------

_ALTERS = [
    "ALTER TABLE ItemNode ADD blob STRING DEFAULT ''",
    "ALTER TABLE GameState ADD post_state STRING DEFAULT ''",
]


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_post_engine"):
        return
    from db import schema as _schema
    _schema.ensure_migrations(conn)
    for stmt in _ALTERS:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    conn.__dict__["_sov_ddl_post_engine"] = True


def configure(conn, route_engine=None):
    """Idempotent; called at boot and again on every rebind."""
    global _route_engine
    if route_engine is not None:
        _route_engine = route_engine
    ensure_schema(conn)


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, params=None):
    r = _rows(conn, q, params)
    return r[0] if r else None


def _crc(s):
    return zlib.crc32(str(s).encode("utf-8")) & 0xFFFFFFFF


def _now_abs(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not row or row[0] is None:
        return 0
    return row[0].toordinal() * 1440 + int(row[1] or 0)


def _name_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return row[0] if row else "someone"


def _is_dead(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.is_dead, false)", {"id": cid})
    return bool(row[0]) if row else True


def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


# ---------------------------------------------------------------------------
# post_state blob — day cursor + the daily counters of the quantity ledger
# ---------------------------------------------------------------------------

def _load_state(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.post_state")
    try:
        return json.loads(row[0]) if row and row[0] else {}
    except (TypeError, ValueError):
        return {}


def _save_state(conn, st):
    conn.execute("MATCH (g:GameState) SET g.post_state = $v",
                 {"v": json.dumps(st)})


def _counters(st, day_ord):
    """Day-keyed mint counters; reset when the calendar turns."""
    if st.get("day") != day_ord:
        st["day"] = day_ord
        st["minted"] = {}          # origin -> world count today
        st["minted_fort"] = {}     # f"{origin}|{place}" -> count today
        st["remote_replies"] = 0
    st.setdefault("minted", {})
    st.setdefault("minted_fort", {})
    st.setdefault("remote_replies", 0)
    return st


# ---------------------------------------------------------------------------
# Letter CRUD
# ---------------------------------------------------------------------------

def _parse_blob(blob_str):
    try:
        b = json.loads(blob_str) if blob_str else None
    except (TypeError, ValueError):
        b = None
    return b if isinstance(b, dict) and b.get("kind") == "letter" else None


def load_letter(conn, lid):
    row = _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.blob", {"id": lid})
    if not row:
        return None
    b = _parse_blob(row[0])
    if b is not None:
        b["id"] = lid
    return b


def save_letter(conn, letter):
    b = {k: v for k, v in letter.items() if k != "id"}
    conn.execute("MATCH (i:ItemNode {id: $id}) SET i.blob = $b",
                 {"id": letter["id"], "b": json.dumps(b)})


def set_state(conn, letter, state, **extra):
    letter["state"] = state
    letter.update(extra)
    save_letter(conn, letter)
    if state == "read" and letter.get("id"):
        try:
            conn.execute("MATCH (i:ItemNode {id: $id}) WHERE i.name = 'A sealed letter' SET i.name = 'A letter'", {"id": letter["id"]})
        except Exception as exc:
            print(f"[post] letter item rename skipped: {exc}")


def all_letters(conn):
    """Every letter in the world, blob-parsed. Letters are few by design
    (ACTIVE_LETTER_CAP), so one scan is the cheap early-out for both passes."""
    out = []
    try:
        rows = _rows(conn, "MATCH (i:ItemNode) WHERE i.id STARTS WITH 'ltr_' "
                           "RETURN i.id, i.blob")
    except Exception:
        return []  # blob column missing (pre-migration world): fail soft
    for lid, blob_str in rows:
        b = _parse_blob(blob_str)
        if b is not None:
            b["id"] = lid
            out.append(b)
    return out


def _active(letters):
    return [l for l in letters if l.get("state") not in TERMINAL_STATES]


def _thread_id(a, b):
    lo, hi = sorted([a or "", b or ""])
    return f"cor_{_crc(lo + '|' + hi):08x}"


def _detach_item(conn, lid):
    conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) "
                 "DELETE r", {"i": lid})
    conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                 "DELETE r", {"i": lid})


def _place_item(conn, lid, room_id):
    _detach_item(conn, lid)
    conn.execute("MATCH (i:ItemNode {id: $i}), (l:LocationNode {id: $l}) "
                 "CREATE (i)-[:ITEM_AT]->(l)", {"i": lid, "l": room_id})


def _give_item(conn, lid, cid):
    _detach_item(conn, lid)
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": cid, "i": lid})


NO_LLM_MARKER = "(No model is running: this stands for a letter the sender would have written.)"


def no_llm():
    """The probe mode: SOVEREIGN_NO_LLM=1. Only here may a soul-voiced letter
    carry the plain NO_LLM marker body; a live model's failure never does."""
    return _os.environ.get("SOVEREIGN_NO_LLM") == "1"


def model_client():
    """The live model's client, or None (no client, or the probe mode)."""
    if no_llm():
        return None
    try:
        import mainref
        m = mainref.live_main()
        return getattr(m, "ai_client", None) if m else None
    except Exception:
        return None


def create_letter(conn, sender_cid, recipient_cid, body, intent="news",
                  signed=True, origin="player", reply_to="", drama_ev="",
                  events_out=None, sent_minute=None, gist="", draft=None,
                  from_place=None, allow_captive=False):
    """THE mint — every letter in the world is born here, and every
    non-player origin pays the quantity ledger's toll. Returns the letter
    id, or None when a cap defers the mint (callers treat None as 'not
    today', never as an error).

    `gist`: the letter in plain English (db/letter_form.py), when its writer
    gave one. `draft`: {"purpose", "facts", "deliver"} for a SOUL-VOICED
    letter whose words the model writes later (word.py's draft pass): it is
    minted with no body and held (`unwritten`) until then. Under NO_LLM the
    plain marker body stands in at once; a live model's failure never does.

    `from_place`: where the letter departs from when it is NOT the sender's home place - the lord
    sealing a letter inside a town's post house (db/post_house.pen_town). Default: the sender's seat."""
    if not POST_ENABLED:
        return None
    if not allow_captive and origin not in ("instrument", "smuggled") and sender_cid:
        try:
            from db import dungeon as _dg_pe
            if _dg_pe.edge_of(conn, sender_cid):
                return None
        except Exception:
            pass
    # A petition's letter carries its mark from the mint, so the lapse void
    # sees it unwritten in the nook and under NO_LLM (word.py's scan).
    _is_pet_ltr = isinstance(draft, dict) and draft.get("purpose") == "petition"
    if draft and not (body or "").strip() and no_llm():
        body, draft = NO_LLM_MARKER, None
    # sent_minute: a catch-up pass replaying day d seals the letter ON d, not at the jump's end (C8 review)
    now = int(sent_minute) if sent_minute else _now_abs(conn)
    day_ord = now // 1440
    from_place = from_place or place_of_char(conn, sender_cid)
    to_place = place_of_char(conn, recipient_cid)

    # Sealed instruments (war epic M5) are legal state, not chatter — a
    # summons can no more be "deferred by the cap" than a law can.
    if origin not in ("player", "instrument", "smuggled"):
        letters = all_letters(conn)
        if len(_active(letters)) >= ACTIVE_LETTER_CAP:
            return None
        st = _counters(_load_state(conn), day_ord)
        per_fort = {"drama": DRAMA_PER_FORT_PER_DAY,
                    "idle": IDLE_PER_FORT_PER_DAY}.get(origin)
        per_world = {"idle": IDLE_PER_WORLD_PER_DAY}.get(origin)
        if origin == "drama":
            active_drama = [l for l in _active(letters)
                            if l.get("origin") == "drama"]
            if len(active_drama) >= DRAMA_ACTIVE_CAP:
                return None
        fkey = f"{origin}|{from_place or '?'}"
        if per_fort is not None and st["minted_fort"].get(fkey, 0) >= per_fort:
            return None
        if per_world is not None and st["minted"].get(origin, 0) >= per_world:
            return None
        st["minted_fort"][fkey] = st["minted_fort"].get(fkey, 0) + 1
        st["minted"][origin] = st["minted"].get(origin, 0) + 1
        _save_state(conn, st)

    cap = BODY_MAX if origin == "player" else NPC_BODY_MAX
    if origin == "instrument":
        cap = NPC_BODY_MAX
    # A beat-born letter keys on its drama event, not the clock: the beat
    # id is already deterministic per (fort, day, slot), so daily play and
    # a catch-up jump replay converge on the SAME letter (the drama probe's
    # world-equivalence gate). Clock-keyed ids remain for free-willed mail.
    id_salt = drama_ev if (origin == "drama" and drama_ev) else now
    lid = f"ltr_{_crc(f'{sender_cid}|{recipient_cid}|{id_salt}|{origin}'):08x}"
    if _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.id", {"id": lid}):
        base = lid
        lid = f"{base}{_crc(body or '') % 97:02d}"
        n = 1
        while _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.id", {"id": lid}):
            n += 1                 # a third same-minute letter from one hand (a digest and
            lid = f"{base}{n:02d}x"  # tomorrow's) must still mint, not fail on a duplicate id
    blob = {
        "kind": "letter", "body": (body or "")[:cap],
        "sender_cid": sender_cid, "recipient_cid": recipient_cid,
        "intent": intent, "signed": bool(signed), "state": "queued",
        "origin": origin, "sent_minute": now,
        "from_place": from_place or "", "to_place": to_place or "",
        "reply_to": reply_to or "",
        "thread_id": _thread_id(sender_cid, recipient_cid),
        "reply_due_minute": 0, "courier_cid": "", "drop_room": "",
        "read_minute": 0, "returned": False, "drama_ev": drama_ev or "",
    }
    try:
        from db import letter_form as _lf
        _g = _lf.clean_gist(gist)
        if _g:
            blob["gist"] = _g
    except Exception:
        pass
    if draft:
        blob["draft"] = dict(draft)
    if _is_pet_ltr:
        blob["petition_letter"] = True
    try:
        conn.execute(
            "CREATE (i:ItemNode {id: $id, name: 'A sealed letter', value: 1, "
            "bonus: '', blob: $b})", {"id": lid, "b": json.dumps(blob)})
    except Exception as exc:
        print(f"[post] mint failed (blob column missing?): {exc}")
        return None
    nook = post_nook(conn, from_place) if from_place else None
    if nook:
        _place_item(conn, lid, nook)
    if events_out is not None and origin == "player":
        events_out.append("You seal the letter and leave it for the post.")
    if (body or "").strip() and origin != "instrument":
        try:        # cases C6b: a soul under the spymaster's read has his letters copied to the lord
            from db import officer_missions as _om
            _om.read_letters_hook(conn, dict(blob, id=lid), now)
        except Exception as exc:
            print(f"[post] letters read hook skipped: {exc}")
    return lid


def copy_letter_for(conn, letter, lord_cid, officer_cid, now):
    """A readable COPY of a letter between two other souls, in the lord's own hand (cases C6b; the same
    terminal 'purloined' + intercepted shape spy_staff.mint_intercept makes, so nothing rides and nothing
    replies). -> the copy's id, or ''."""
    lid = create_letter(conn, letter.get("sender_cid"), letter.get("recipient_cid"), letter.get("body") or "",
                        intent=letter.get("intent") or "news", signed=bool(letter.get("signed", True)),
                        origin="instrument", sent_minute=int(letter.get("sent_minute") or now),
                        gist=letter.get("gist") or "", from_place=letter.get("from_place") or None)
    if not lid:
        return ""
    cp = load_letter(conn, lid)
    if cp is not None:
        cp.update(read_copy_of=letter.get("id") or "", intercepted=True,
                  intercepted_by=officer_cid, intercept_released=True, purloined_by=officer_cid,
                  reply_due_minute=0)
        for k in ("greeting", "closing", "form", "body_is_form"):
            if letter.get(k):
                cp[k] = letter[k]
        if letter.get("deed_ids"):
            cp["deed_ids"] = [str(d) for d in letter["deed_ids"]][:3]
        _give_to_player(conn, cp, lord_cid, state="purloined")
    return lid


def _keep_reply_decision(conn, orig, outcome, gist):
    """The soul who answered a letter (or pointedly did not) keeps that in his DECISION LEDGER
    (user 11-05): data - to whom, what came of it, and the gist of what he wrote (his own
    model-written summary) - so in dialogue he knows he chose silence, or what he wrote back.
    Only when it touches the lord or a soul he knows (ruler_mind.touches). Never raises."""
    try:
        from db import ruler_mind
        rcid, scid = orig.get("recipient_cid"), orig.get("sender_cid")
        if not rcid or not scid:
            return False
        if not ruler_mind.touches(conn, rcid, [scid]):
            return False
        data = {"letter_from": _sender_label(conn, orig, rcid), "outcome": outcome}
        if (gist or "").strip():
            data["wrote"] = gist
        from db import decisions
        return decisions.record(conn, rcid, "reply_letter", data)
    except Exception as exc:
        print(f"[post] reply decision not kept: {exc}")
        return False


def create_reply(conn, orig, body, no_reply=False, gist="", answered_gist=""):
    """A recipient answers (or pointedly does not). Marks the original
    terminal and, unless silent, mints the return letter addressed back.
    `gist` is the reply's own; `answered_gist` is the replier's gist of the
    letter answered, kept on THAT letter if it has none (the lord's own
    letters get theirs this way) and, if it is new, written into the
    replier's long memory."""
    now = _now_abs(conn)
    try:
        from db import letter_form as _lf
        ag = _lf.clean_gist(answered_gist)
    except Exception:
        ag = ""
    if ag and not orig.get("gist"):
        orig["gist"] = ag
        write_letter_memory(conn, orig["recipient_cid"], orig, now, ag)
    if no_reply:
        set_state(conn, orig, "ignored", read_minute=orig.get("read_minute") or now)
        _keep_reply_decision(conn, orig, "chose silence", "")
        return None
    lid = create_letter(
        conn, orig["recipient_cid"], orig["sender_cid"], body,
        intent=orig.get("intent", "news"), signed=True, origin="reply",
        reply_to=orig["id"], gist=gist)
    set_state(conn, orig, "replied", read_minute=orig.get("read_minute") or now)
    if lid:
        _keep_reply_decision(conn, orig, "wrote back", gist)
    if lid and (orig.get("visit_id") or orig.get("matter_answers")):
        # an answer about a visit carries that visit, so the lord's reading it
        # teaches him how it stands (visits.on_reply)
        try:
            from db import visits
            visits.on_reply(conn, orig, lid)
        except Exception as exc:
            print(f"[post] reply's visit not linked: {exc}")
    return lid


# ---------------------------------------------------------------------------
# Letters as a very slow conversation (user, 2026-11-03)
# ---------------------------------------------------------------------------

THREAD_FULL = 3              # the last letters quoted whole; older ones by gist
THREAD_BODY_MAX = 1200       # a body longer than this is quoted by its gist
# (The thread's header and line frames live in dialogue_dynamic_ext as DYN_LETTERS_*.)
_OPENED_STATES = ("read", "replied", "ignored")


def letter_gist(letter):
    """The letter's gist: the writer's own, else its first sentence."""
    g = (letter.get("gist") or "").strip()
    if g:
        return g
    from db import letter_form
    return letter_form.first_sentence_gist(letter.get("body"))


def _thread_name(conn, viewer, other):
    """Who `other` is to `viewer`: the name only if the viewer knows it."""
    try:
        from db import name_knowledge
        if name_knowledge.knows_name(conn, viewer, other):
            return _name_of(conn, other)
    except Exception:
        pass
    return "the lord" if other == _player_id(conn) else "a stranger"


def thread_letters(conn, cid_a, cid_b, exclude=(), letters=None, pid=None):
    """The DELIVERED letters between two souls, oldest first. A letter the
    lord received counts only once he has opened it (a soul cannot quote what
    he has not read); one an NPC received counts from the moment it lands.
    Never a draft, a letter on the road, or one held in a nook."""
    # `letters` / `pid`: a caller asking for several threads in one turn (the
    # parley, one per person present) loads the world's letters ONCE and
    # passes them in, rather than a full scan per person per turn.
    if pid is None:
        pid = _player_id(conn)
    out = []
    pair = {cid_a, cid_b}
    src = all_letters(conn) if letters is None else letters
    for l in sorted((x for x in src
                     if {x.get("sender_cid"), x.get("recipient_cid")} == pair),
                    key=lambda x: (x.get("sent_minute", 0), x["id"])):
        if l["id"] in exclude or unwritten(conn, l):
            continue
        ok = _OPENED_STATES if l.get("recipient_cid") == pid \
            else _UNREAD_STATES + _OPENED_STATES
        if l.get("state") not in ok:
            continue
        if not ((l.get("body") or "").strip() or l.get("gist")):
            continue
        out.append(l)
    return out


def letter_thread_block(conn, cid_a, cid_b, as_cid, exclude=(), letters=None,
                        pid=None):
    """The letters between two souls as `as_cid` remembers them: the last
    THREAD_FULL in full, older ones by gist. '' when none were delivered.
    Rides every letter-writing prompt and the parley's per-turn block, never
    the byte-stable knowledge section."""
    ls = thread_letters(conn, cid_a, cid_b, exclude=exclude, letters=letters,
                        pid=pid)
    # A letter still lying where the courier left it is not yet in its
    # reader's hand (Argon review 11-03): he cannot recall what he has not
    # picked up. Its writer remembers it all the same.
    ls = [l for l in ls
          if not (l.get("recipient_cid") == as_cid
                  and l.get("state") == "delivered_room")]
    if not ls:
        return ""
    import dialogue_dynamic_ext as ddx
    other = cid_b if as_cid == cid_a else cid_a
    name = _thread_name(conn, as_cid, other)
    from db import when as _when
    lines = [ddx.fill(ddx.DYN_LETTERS_HEADER, name=name)]
    first_full = len(ls) - THREAD_FULL
    for i, l in enumerate(ls):
        # (An unsigned letter is unsigned against a FINDER; this block only
        # ever goes to the two correspondents, and its reader knows the hand.)
        who = "you" if l.get("sender_cid") == as_cid else name
        on = _when.day_words(l.get("sent_minute"))
        lead = (ddx.fill(ddx.DYN_LETTERS_LEAD_DATED, on=on, who=who) if on
                else ddx.fill(ddx.DYN_LETTERS_LEAD, who=who))
        body = " ".join(str(l.get("body") or "").split())
        if i >= first_full and body and len(body) <= THREAD_BODY_MAX:
            lines.append(ddx.fill(ddx.DYN_LETTERS_QUOTED, lead=lead, body=body))
        else:
            lines.append(ddx.fill(ddx.DYN_LETTERS_GIST, lead=lead, gist=letter_gist(l)))
    return "\n".join(lines)


def write_letter_memory(conn, reader_cid, letter, now, gist):
    """A letter the reader took in, kept as a long memory holding its gist
    (about the other correspondent). Once per (letter, reader)."""
    if not (reader_cid and gist):
        return None
    other = letter.get("sender_cid") if letter.get("recipient_cid") == reader_cid \
        else letter.get("recipient_cid")
    mid = f"mem_ltr_{letter['id']}_{reader_cid}"
    try:
        if _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": mid}):
            return mid
        from db import drama_engine as de
        from db import when as _when
        on = _when.day_words(letter.get("sent_minute") or now)
        label = (_sender_label(conn, letter, reader_cid)
                 if letter.get("recipient_cid") == reader_cid
                 else _thread_name(conn, reader_cid, other))
        text = (f"A letter came to me from {label}, written {on}: {gist}"
                if letter.get("recipient_cid") == reader_cid else
                f"I wrote to {label}, {on}: {gist}").replace('"', "'")
        conn.execute(
            "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, "
            "memory_type: 'long_term', current_date: $d, importance: 5, "
            "emotional_resonance: 4, moments: '', deed_id: ''})",
            {"id": mid, "s": text[:400], "d": de.date_of_abs(now)})
        conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                     "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": reader_cid, "m": mid})
        if other:
            conn.execute("MATCH (m:MemoryNode {id: $m}), (t:Character {id: $t}) "
                         "CREATE (m)-[:ABOUT_CHARACTER]->(t)", {"m": mid, "t": other})
        return mid
    except Exception as exc:
        print(f"[post] letter memory skipped: {exc}")
        return None


def finish_draft(conn, letter, parts, now=None):
    """The model has written a held soul-voiced letter: lay its words, gist,
    greeting and closing on it, and let it go where its mint meant it to go
    (into the recipient's hand, onto a room's floor, or on with the post)."""
    from db import letter_form
    now = now or _now_abs(conn)
    draft = letter.pop("draft", None) or {}
    letter["body"] = str(parts.get("body") or "")[:NPC_BODY_MAX]
    g = letter_form.clean_gist(parts.get("gist"))
    if g:
        letter["gist"] = g
    letter_form.apply_parts(letter, parts.get("greeting") or "",
                            parts.get("closing") or "")
    save_letter(conn, letter)
    deliver = draft.get("deliver") or ""
    if deliver == "hand":
        _give_item(conn, letter["id"], letter["recipient_cid"])
        set_state(conn, letter, "delivered_hand")
        _receive_memory(conn, letter, now)
    elif deliver == "room":
        # laid in its room only now it is written (a draft lies nowhere)
        if letter.get("drop_room"):
            _place_item(conn, letter["id"], letter["drop_room"])
        set_state(conn, letter, "delivered_room", delivered_minute=now)
    elif deliver == "intercept":
        # a copy of a letter between two OTHER souls, made by the lord's agent
        # (spy_staff.mint_intercept): terminal, so nothing rides and nothing
        # replies; in the lord's hand once the agent's report has reached him
        # (spy_staff.release_intercept), else when that happens
        set_state(conn, letter, "purloined",
                  purloined_by=letter.get("intercepted_by") or "")
        if letter.get("intercept_released"):
            pid = _player_id(conn)
            if pid:
                _give_to_player(conn, letter, pid, state="purloined")
    if deliver != "intercept" and (letter.get("body") or "").strip():
        try:        # cases C6b: a drafted letter is copied once its words are written
            from db import officer_missions as _om
            _om.read_letters_hook(conn, letter, now)
        except Exception as exc:
            print(f"[post] letters read hook skipped: {exc}")
    return letter


# ---------------------------------------------------------------------------
# Places & nooks
# ---------------------------------------------------------------------------

_PLACE_TYPES = "['Fortification', 'Settlement', 'Village', 'Hamlet']"
_PLACE_TYPE_SET = ("Fortification", "Settlement", "Village", "Hamlet")


@pass_memo.memo("post.bed_of", r"SLEEPS_AT")
def _sleep_rooms(conn, cid):
    return tuple(r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
              "RETURN r.id ORDER BY r.id", {"id": cid}) if r[0])


# Pass memo (db/pass_memo.py): reads a soul's bed (SLEEPS_AT), anchor (LOCATED_IN) and the
# location tree's CONTAINS / type, so a write naming any of them drops it.
@pass_memo.memo("post.place_of_char", r"SLEEPS_AT|LOCATED_IN|CONTAINS|\btype\b|LocationNode")
def place_of_char(conn, cid):
    """The fort or settlement a character calls home: their bed's roof
    first, their anchor's roof second, the anchor itself last."""
    from db import word
    tree = word.loc_tree(conn)
    if tree is not None:
        parents_of, _c, type_of = tree
        best = min((p for rid in _sleep_rooms(conn, cid) for mid in parents_of.get(rid, ())
                    for p in parents_of.get(mid, ()) if type_of.get(p) in _PLACE_TYPE_SET), default=None)
        if best is not None:
            return best
        row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(x:LocationNode) RETURN x.id", {"id": cid})
        if not row or not row[0]:
            return None
        xid = row[0]
        if type_of.get(xid) in _PLACE_TYPE_SET:
            return xid
        p1 = next((p for p in parents_of.get(xid, ()) if type_of.get(p) in _PLACE_TYPE_SET), None)
        return p1 or min((p for mid in parents_of.get(xid, ()) for p in parents_of.get(mid, ())
                          if type_of.get(p) in _PLACE_TYPE_SET), default=None)
    row = _one(conn,
               "MATCH (p:LocationNode)-[:CONTAINS]->(:LocationNode)"
               "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character {id: $id}) "
               f"WHERE p.type IN {_PLACE_TYPES} RETURN p.id ORDER BY p.id LIMIT 1", {"id": cid})
    if row:
        return row[0]
    row = _one(conn,
               "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(x:LocationNode) "
               "RETURN x.id, x.type", {"id": cid})
    if not row:
        return None
    xid, xtype = row
    if xtype in _PLACE_TYPE_SET:
        return xid
    for hops in ("-[:CONTAINS]->", "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"):
        up = _one(conn,
                  f"MATCH (p:LocationNode){hops}(x:LocationNode {{id: $id}}) "
                  f"WHERE p.type IN {_PLACE_TYPES} RETURN p.id ORDER BY p.id LIMIT 1",
                  {"id": xid})
        if up:
            return up[0]
    return None


def post_nook(conn, place_id):
    """Where this place's mail waits: the first room down the NOOK_ROLES
    cascade, else the inn's common room, else None. Sorted by room id so
    every process picks the same nook forever."""
    if not place_id:
        return None
    by_role = {}
    inn_rooms = []
    for rid, blob_str, bname in _rows(
            conn,
            "MATCH (p:LocationNode {id: $pid})-[:CONTAINS]->(b:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode) "
            "WHERE b.type = 'Structure' AND rm.type = 'Room' "
            "RETURN rm.id, rm.blob, b.name", {"pid": place_id}):
        role = None
        if blob_str:
            try:
                role = json.loads(blob_str).get("room_role")
            except (TypeError, ValueError):
                role = None
        if role:
            by_role.setdefault(role, []).append(rid)
        name = bname or ""
        if "Inn" in name or "Tavern" in name:
            inn_rooms.append(rid)
    for role in NOOK_ROLES:
        pool = sorted(by_role.get(role) or [])
        if pool:
            return pool[0]
    return sorted(inn_rooms)[0] if inn_rooms else None


def _bed_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                     "(r:LocationNode) RETURN r.id", {"id": cid})
    if row:
        return row[0]
    row = _one(conn,
               "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(b:LocationNode)"
               "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
               "RETURN r.id ORDER BY r.id LIMIT 1", {"id": cid})
    if row:
        return row[0]
    # Anchored at the place node itself (fresh hires, unhoused rulers):
    # any room under any of its structures serves as their chamber.
    row = _one(conn,
               "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(:LocationNode)"
               "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) "
               "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
               {"id": cid})
    return row[0] if row else None


_DESK_RE = re.compile(r"writing desk|writing table|escritoire|lectern", re.I)
CARRIED_LETTER_CAP = 10
DESK_FOLDERS = ("incoming", "diplomacy", "matters", "archive")


def carried_letters(conn, pid):
    out = []
    for lid, raw in _rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                                 "WHERE i.id STARTS WITH 'ltr_' RETURN i.id, coalesce(i.blob, '') ORDER BY i.id",
                          {"c": pid}):
        b = _parse_blob(raw)
        if b is not None and not isinstance(b.get("placed"), dict):
            b["id"] = lid
            out.append((lid, b))
    return out


def can_carry_letter(conn, pid, count=1):
    n = len(carried_letters(conn, pid))
    return (n + int(count) <= CARRIED_LETTER_CAP, n, CARRIED_LETTER_CAP)


def _give_to_player(conn, letter, pid, *, state=None, **extra):
    st = state or letter.get("state") or "delivered_hand"
    if can_carry_letter(conn, pid)[0]:
        _give_item(conn, letter["id"], pid)
        set_state(conn, letter, st, drop_room="", desk_id="", **extra)
        return True
    desk = desk_room_of(conn, pid) or _bed_of(conn, pid)
    if desk:
        _place_item(conn, letter["id"], desk)
        set_state(conn, letter, st if st in ("read", "replied", "purloined") else "delivered_room",
                  drop_room=desk, desk_id="", **extra)
        return False
    _give_item(conn, letter["id"], pid)
    set_state(conn, letter, st, drop_room="", desk_id="", **extra)
    return True


def desk_in_room(conn, room_id, desk_id=""):
    if not room_id:
        return None
    desks = [aid for aid, nm in _rows(
        conn, "MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
              "WHERE a.type = 'AssetPoint' RETURN a.id, a.name ORDER BY a.id", {"r": room_id})
        if nm and _DESK_RE.search(nm)]
    if not desks or not desk_id:
        return desks[0] if desks else None
    base = desk_id.rsplit(":", 1)[0] if ":" in desk_id else desk_id
    return next((d for d in desks if d == desk_id or d == base), None)


def _room_has_desk(conn, room_id):
    """True when a furniture station of the room reads as a letter desk (the
    client's own test, InteriorTier.ts: writing desk / table / escritoire /
    lectern)."""
    for (nm,) in _rows(
            conn,
            "MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
            "WHERE a.type = 'AssetPoint' RETURN a.name ORDER BY a.id",
            {"r": room_id}):
        if nm and _DESK_RE.search(nm):
            return True
    return False


def desk_room_of(conn, pid):
    """The room at the lord's seat that holds his letter desk: his own bed
    room if a desk stands in it, else a 'study' of his seat with one, else his
    bed room (so a lord with no desk at all still has a place for his mail)."""
    bed = _bed_of(conn, pid)
    try:
        if bed and _room_has_desk(conn, bed):
            return bed
        seat = place_of_char(conn, pid)
        if seat:
            held = []
            for rid, blob_str in _rows(
                    conn,
                    "MATCH (p:LocationNode {id: $pid})-[:CONTAINS]->"
                    "(b:LocationNode)-[:CONTAINS]->(rm:LocationNode) "
                    "WHERE b.type = 'Structure' AND rm.type = 'Room' "
                    "RETURN rm.id, rm.blob ORDER BY rm.id", {"pid": seat}):
                try:
                    role = json.loads(blob_str).get("room_role") if blob_str else None
                except (TypeError, ValueError):
                    role = None
                if _room_has_desk(conn, rid):
                    # study first, then the solar, then any room with a desk
                    # (report 20261104-002239: his desk stood in his solar, the
                    # letters went to the bedchamber and 'Take them with you'
                    # said he was not at his desk)
                    rank = 0 if role == "study" else 1 if role == "solar" else 2
                    held.append((rank, rid))
            if held:
                return min(held)[1]
    except Exception as exc:
        print(f"[post] desk lookup skipped: {exc}")
    return bed


_UNREAD_STATES = ("delivered_hand", "delivered_room", "collected")


def unread_for(conn, pid):
    """The lord's unread mail (the statecraft_api _UNREAD definition):
    {"unread": n, "on_desk": m, "newest_minute": t}. on_desk counts the
    letters lying in his desk room; t is the newest of their drop minutes."""
    try:
        from statecraft_api import _UNREAD as unread_states
    except Exception:
        unread_states = _UNREAD_STATES
    desk = desk_room_of(conn, pid)
    unread = on_desk = newest = 0
    for l in all_letters(conn):
        if l.get("recipient_cid") != pid or l.get("state") not in unread_states:
            continue
        unread += 1
        if (l.get("state") == "delivered_room" and desk
                and l.get("drop_room") == desk):
            on_desk += 1
            newest = max(newest, int(l.get("delivered_minute") or 0))
    return {"unread": unread, "on_desk": on_desk, "newest_minute": newest}


def gather_desk(conn, pid, now_min, room_id=None, desk_id=None, letter_ids=None):
    """Take letters lying on the desk into hand (capped at CARRIED_LETTER_CAP),
    preserving state on read/replied/purloined letters."""
    home_desk = desk_room_of(conn, pid)
    room_id = room_id or home_desk
    if not room_id:
        return []
    slots = max(0, CARRIED_LETTER_CAP - len(carried_letters(conn, pid)))
    if slots <= 0:
        return []
    wanted = set(letter_ids) if letter_ids else None
    desk_id = (desk_id or "").rsplit(":", 1)[0]
    out = []
    for l in sorted(all_letters(conn), key=lambda x: x.get("sent_minute", 0)):
        if wanted is not None and l["id"] not in wanted:
            continue
        if desk_id and (l.get("desk_id") or "") not in ("", desk_id):
            continue
        if l.get("state") in ("queued", "in_transit", "lost", "ignored"):
            continue
        if not (l.get("sender_cid") == pid or _delivery_target(l) == pid or l.get("state") == "purloined"):
            continue
        if (l.get("drop_room") or "") not in ("", room_id):
            continue
        at = _one(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(r:LocationNode) RETURN r.id", {"i": l["id"]})
        if not at or at[0] != room_id:
            continue
        _give_item(conn, l["id"], pid)
        new_st = l["state"] if l.get("state") in ("read", "replied", "purloined") else "delivered_hand"
        set_state(conn, l, new_st, drop_room="", desk_id="")
        out.append(l["id"])
        if len(out) >= slots:
            break
    return out


def store_desk(conn, pid, room_id, desk_id="", letter_ids=None, folder=None):
    carried = {lid for lid, _ in carried_letters(conn, pid)}
    err = {"ok": False, "stored": [], "count": 0, "carried": len(carried), "cap": CARRIED_LETTER_CAP}
    d_id = desk_in_room(conn, room_id, desk_id)
    if not room_id or not d_id:
        return {**err, "reason": "not_at_desk"}
    home_desk = desk_room_of(conn, pid)
    if home_desk and room_id != home_desk:
        return {**err, "reason": "not_own_desk"}
    if not letter_ids:
        return {**err, "reason": "no_letters"}
    if folder and folder not in DESK_FOLDERS:
        return {**err, "reason": "bad_folder"}
    stored = []
    for lid in letter_ids:
        l = load_letter(conn, lid) if lid in carried else None
        if l is None:
            continue
        _place_item(conn, lid, room_id)
        st = l.get("state") or "read"
        new_st = st if st in ("read", "replied", "purloined") else "delivered_room"
        set_state(conn, l, new_st, drop_room=room_id, desk_id=d_id, **({"folder": folder} if folder else {}))
        stored.append(lid)
    return {"ok": True, "stored": stored, "count": len(stored), "desk_id": d_id,
            "carried": len(carried_letters(conn, pid)), "cap": CARRIED_LETTER_CAP}


def organize_letters(conn, pid, room_id, letter_ids, folder):
    if folder not in DESK_FOLDERS:
        return {"ok": False, "reason": "bad_folder", "updated": [], "folder": folder, "count": 0}
    carried, updated = {lid for lid, _ in carried_letters(conn, pid)}, []
    for lid in (letter_ids or []):
        if lid not in carried and (not room_id or not _one(
                conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(r:LocationNode {id: $r}) RETURN i.id",
                {"i": lid, "r": room_id})):
            continue
        l = load_letter(conn, lid)
        if not l or not (l.get("sender_cid") == pid or _delivery_target(l) == pid or l.get("state") == "purloined"):
            continue
        l["folder"] = folder
        save_letter(conn, l)
        updated.append(lid)
    return {"ok": True, "updated": updated, "folder": folder, "count": len(updated)}


# ---------------------------------------------------------------------------
# Shared delivery verbs
# ---------------------------------------------------------------------------

def _sender_label(conn, letter, viewer_cid):
    """How the recipient (or any reader) would name the hand that wrote it."""
    if not letter.get("signed"):
        return "an unsigned hand"
    try:
        from db import name_knowledge
        if not name_knowledge.knows_name(conn, viewer_cid, letter["sender_cid"]):
            return "a hand you do not know"
    except Exception:
        pass
    return _name_of(conn, letter["sender_cid"])


def _courier_why(conn, letter, pid):
    """What the courier has come to say, as a FACT for his opening writer
    (never words for his mouth). The sender is named only as the lord would
    know the hand: a stranger's seal names nobody."""
    if letter.get("returned"):
        return ("The lord's own letter has come back undelivered: the one "
                "it was written to is dead.")
    if not letter.get("signed"):
        who = "an unsigned hand"
    else:
        known = True
        try:
            from db import name_knowledge
            known = name_knowledge.knows_name(conn, pid, letter["sender_cid"])
        except Exception:
            pass
        who = (_name_of(conn, letter["sender_cid"]) if known
               else "a hand the lord does not know")
    return f"A sealed letter has come for the lord, from {who}."


def _post_stopped_word(conn, from_place, batch, why_fact):
    """The post cannot ride with the lord's own letters in the bag: whoever
    of the house is at hand tells him so, in their own words (db/word.py).
    Once per stranded batch — the word is keyed on its oldest letter."""
    mine = [l for l in batch if l.get("origin") == "player"]
    if not mine:
        return None
    try:
        from db import word
        from db.household_generator import page_of
        pid = _player_id(conn)
        oldest = min(int(l.get("sent_minute") or 0) for l in mine)
        return word.send_word(
            conn, facts=[why_fact], subjects=[], origin_id=from_place,
            scope=word.HERE, kind="post_stopped", at_minute=oldest,
            bearer=page_of(conn, pid) if pid else None,
            until=_now_abs(conn) + 1440)
    except Exception as exc:
        print(f"[post] word of the stopped post skipped: {exc}")
        return None


def _receive_memory(conn, letter, now):
    """The letter lands in an NPC's hands: a memory, and a date to answer."""
    rcid = letter["recipient_cid"]
    if letter.get("burnt_out"):
        # P9: word that a kinsman's house was burnt - she now knows it and is sorry (db/raid_burn)
        try:
            from db import raid_burn
            raid_burn.on_letter_received(conn, letter, now)
        except Exception as exc:
            print(f"[post] burnt-house news skipped: {exc}")
    # A signed hand teaches its name to the NPC who receives it, as it does the
    # lord on reading (post_api.read_letter) - OPEN_ITEMS L1872.
    if letter.get("signed") and letter.get("sender_cid"):
        try:
            from db import name_knowledge
            name_knowledge.ensure_knows_name(conn, rcid, letter["sender_cid"], "letter", now)
        except Exception as exc:
            print(f"[post] signed-letter name skipped: {exc}")
    try:
        from db import idle_engine
        label = _sender_label(conn, letter, rcid)
        idle_engine._write_event_memory(
            conn, rcid, f"A letter reached {_name_of(conn, rcid)}, from "
                        f"{label}.", now)
    except Exception as exc:
        print(f"[post] receive memory skipped: {exc}")
    # ...and, when the letter has a gist, the long memory of what it said
    # (the lord's own letters get theirs when the reply is written).
    if (letter.get("gist") or "").strip():
        write_letter_memory(conn, rcid, letter, now, letter["gist"])
    letter["reply_due_minute"] = (now + REPLY_DELAY_MIN
                                  + _crc(letter["id"]) % REPLY_JITTER_MIN)
    save_letter(conn, letter)


def _made_known_to(conn, letter, cid, now_min):
    """The letter reaches an NPC: every deed it carries (`deed_ids`) becomes
    known to them, via 'letter' (deeds.learn is idempotent - a second road
    teaches nothing twice). A doer of the deed learns nothing new: they did
    it. Never raises; a skipped deed prints."""
    if letter.get("matter_answers") and cid and cid == letter.get("recipient_cid") \
            and not letter.get("returned"):
        # THE LORD'S ANSWER BY LETTER (bug inbox 11-04, db/matter_post.py): it
        # takes effect only now, as it reaches the soul it was written to - a
        # snooper reading it on the road lands nothing, nor does a letter
        # turned back.
        try:
            from db import matter_post
            matter_post.on_delivered(conn, letter, cid, now_min)
        except Exception as exc:
            print(f"[post] matter answers on delivery skipped: {exc}")
    if letter.get("visit_id") and cid and cid == letter.get("recipient_cid") \
            and cid != _player_id(conn) and not letter.get("returned"):
        # A VISIT THE LORD PROPOSED (visits epic, db/visits.py): the soul it
        # was written to answers it NOW, by the keyed rule (yes / no / another
        # day); the reply letter is written later by the model, told the
        # decision as data (visits.answer_lines).
        try:
            from db import visits
            visits.on_letter(conn, letter, cid, now_min)
        except Exception as exc:
            print(f"[post] visit answer on delivery skipped: {exc}")
    if letter.get("contract_ids") and cid and (cid != _player_id(conn)
                                               or letter.get("returned")):
        # A MATCH TOLD BY LETTER (deed reactions P3): the contract it carries
        # reaches its party - told, they answer, and the answer rides back.
        # (The lord is told when he READS one - post_api.read_letter; one
        # RETURNED to its sender frees the row it was riding to.)
        try:
            from db import contracts
            contracts.on_letter(conn, letter, cid, now_min)
        except Exception as exc:
            print(f"[post] contract told by letter skipped: {exc}")
    if is_blackmail_mail(letter) and cid and cid != _player_id(conn)             and not letter.get("returned"):
        # A BLACKMAIL DEMAND (or its answer) reaches an NPC (C7): the demand opens
        # and he answers by the keyed rule at once - the reply rides back by post;
        # an answer reaching an NPC blackmailer lands the coin / pledge / exposure
        # NOW. The letter is then spent: the generic reply lane must not answer it.
        _blackmail_letter_event(conn, letter, cid, now_min)
        if letter.get("state") != "read":
            letter["state"] = "read"
            letter["read_minute"] = now_min
            save_letter(conn, letter)
    if is_betray_mail(letter) and cid and not letter.get("returned"):
        # A SOLD SECRET (or the buyer's payment) reaches a reader (C8): the buyer learns what it carries on
        # reading (speed of word), pays by a return letter; a snooper learns the sold_secret deed (it rides in
        # deed_ids) and the traitor is found out; the payment landing is the coin moving. The player reads his
        # own through post_api.read_letter, so only NPC readers are settled here.
        if cid != _player_id(conn):
            _betray_letter_event(conn, letter, cid, now_min)
            if cid == letter.get("recipient_cid") and letter.get("state") != "read":
                letter["state"] = "read"
                letter["read_minute"] = now_min
                save_letter(conn, letter)
    if is_plot_mail(letter) and cid and cid != _player_id(conn)             and not letter.get("returned"):
        # A PLOT LETTER reaches an NPC (C5): he settles it by rule - an
        # invitation is answered, a reply makes its member (the leader has
        # read it), a warning teaches. The letter is then spent: it must not
        # draw the ordinary reply lane (an invitation is answered by
        # plot_schemes, never by a canned or generic reply).
        try:
            from db import plot_schemes
            plot_schemes.on_letter_delivered(conn, letter, cid, now_min)
        except Exception as exc:
            print(f"[post] plot_schemes.on_letter_delivered skipped: {exc}")
        letter["state"] = "read"
        letter["read_minute"] = now_min
        save_letter(conn, letter)
    if cid and cid != _player_id(conn) and letter.get("word_events")             and not letter.get("returned"):
        # A CARRIER REPORT (C6) reaching an NPC (the snooper, a successor): he
        # learns what it carries; the lord's knowledge commits only when HE reads
        # it (carriers.commit_carrier decides by reader).
        try:
            from db import carriers
            carriers.on_letter_read(conn, letter, cid, now_min)
        except Exception as exc:
            print(f"[post] carrier report to {cid} skipped: {exc}")
    ids = letter.get("deed_ids") or []
    if not ids or not cid:
        return
    if cid == _player_id(conn):
        return      # the lord learns by READING it (post_api.read_letter)
    try:
        from db import deeds
    except Exception as exc:
        print(f"[post] made-known skipped (deeds unavailable): {exc}")
        return
    for did in ids:
        try:
            inv = deeds.involved(conn, did)
            if any(c == cid and r in ("actor", "partner") for c, r in inv):
                continue
            if deeds.learn(conn, cid, did, "letter", now_min) \
                    and any(c == cid and r == "victim" for c, r in inv):
                # The WRONGED, told by letter, may act on it as a witness
                # would (justice_api.tell does the same in a talk).
                try:
                    from db import idle_engine
                    idle_engine.queue_deed_witness(conn, cid, did, now_min)
                except Exception as exc:
                    print(f"[post] victim's turn not queued: {exc}")
        except Exception as exc:
            print(f"[post] made-known {did} to {cid} skipped: {exc}")


def made_known_lines(conn, letter, viewer):
    """The neutral third-person sentences of the deeds a letter carries, with
    the names `viewer` may use (never the lord's "You saw..." view)."""
    out = []
    ids = letter.get("deed_ids") or []
    if not ids:
        return out
    if (is_plot_mail(letter) or is_blackmail_mail(letter) or is_betray_mail(letter)) and viewer and letter.get("recipient_cid") == viewer             and letter.get("state") != "read":
        return out      # a plot letter's seal is unbroken: it makes nothing known yet (speed of word)
    try:
        from db import deeds
        import justice_api
    except Exception as exc:
        print(f"[post] made-known lines skipped: {exc}")
        return out
    now = _now_abs(conn)
    for did in ids:
        try:
            d = deeds.get(conn, did)
            if not d:
                continue
            # A deed is not "made known" to its own doer (a letter about it
            # sent to them tells them only that the writer knows).
            if viewer and any(c == viewer and r in ("actor", "partner")
                              for c, r in deeds.involved(conn, did)):
                continue
            text = justice_api.deed_sentence(conn, d, viewer, now)
            if text:
                out.append(text)
        except Exception as exc:
            print(f"[post] made-known line {did} skipped: {exc}")
    return out


def _order_waits(conn, letter, target):
    """matter_post.order_waits(conn, letter, reader_cid): a letter carrying ORDERS whose officer is abroad."""
    if not letter.get("matter_answers") or letter.get("returned"):
        return False
    try:
        from db import matter_post
        return bool(matter_post.order_waits(conn, letter, target))
    except Exception:
        return False


def _deliver_hand(conn, letter, now, events_out, to_player=False, line=None):
    _give_item(conn, letter["id"], letter["recipient_cid"])
    set_state(conn, letter, "delivered_hand", drop_room="")
    if to_player:
        if events_out is not None:
            events_out.insert(0, line or (
                "A courier finds you — a sealed letter is pressed into "
                "your hand."))
        _player_journal(conn, letter, "A courier put a sealed letter into my hand.")
    else:
        # No line (2026-09-23): a letter put into someone else's hand is
        # nothing the lord sees from wherever he stands.
        _made_known_to(conn, letter, letter["recipient_cid"], now)
        _receive_memory(conn, letter, now)
        try:        # cases C6b: put into a soul's hand under the spymaster's read (copied once)
            from db import officer_missions as _om
            _om.read_letters_hook(conn, letter, now)
        except Exception as exc:
            print(f"[post] letters read hook skipped: {exc}")


def _petition_void(conn, l, pid):
    """OPEN_ITEMS L1801: a petition letter whose petition lapsed is never delivered (word._petition_letter_void)."""
    if not l.get("petition_letter") or not pid:
        return False
    try:
        from db import word
        return bool(word._petition_letter_void(conn, pid, l))
    except Exception as exc:
        print(f"[post] petition letter check skipped: {exc}")
        return False


def _deliver_room(conn, letter, room_id, events_out, line=None):
    # No line either: the letter lies where it was dropped, to be found.
    _place_item(conn, letter["id"], room_id)
    set_state(conn, letter, "delivered_room", drop_room=room_id,
              delivered_minute=_now_abs(conn))
    # AN ORDER LETTER LEFT IN ITS OFFICER'S ROOM is taken up at once, as a
    # hand delivery would be: matter_post.on_delivered fires only from
    # _made_known_to, and the live collect pass needs the officer to stand in
    # that very room, so a same-keep order (look into / accuse) stalled and
    # its button stayed locked (crime-flow A2 item 9). _collect keeps every
    # guard: an officer abroad (order_waits) leaves it on the bed, a dead
    # one returns it, a letter taken off the furniture is purloined.
    if (letter.get("matter_answers") and not letter.get("returned")
            and any(isinstance(a, dict) and a.get("order")
                    for a in (letter.get("matter_answers") or []))
            and _delivery_target(letter)
            and _delivery_target(letter) != _player_id(conn)):
        try:
            _collect(conn, letter, _now_abs(conn))
        except Exception as exc:
            print(f"[post] order letter collect skipped: {exc}")


def _desk_overflow(conn, l, pid, msg, jmsg, events_out):
    desk = desk_room_of(conn, pid) or _bed_of(conn, pid)
    if not desk:
        return False
    _deliver_room(conn, l, desk, None)
    set_state(conn, l, "delivered_room", held_for="", held_until=0)
    if events_out is not None:
        events_out.insert(0, msg)
    _player_journal(conn, l, jmsg)
    return True


def deliver_courier_hand(conn, letter_id, player_id, now_min, events_out=None):
    """The courier is standing before the lord — hand the letter over now.
    Fires when the arrival beat opens the parley (arrival-polish Phase 2)."""
    for l in all_letters(conn):
        if l.get("id") == letter_id:
            if l.get("state") == "delivered_hand":
                return True
            if _petition_void(conn, l, player_id):
                return False
            if not _is_urgent(l):
                from db import opening_pace
                opening_pace.made(conn, now_min)    # the paced courier reached him: today's one visit is spent
            line = ("A courier finds you — a sealed letter is pressed into "
                    "your hand." if not l.get("returned") else
                    "A courier finds you — your own letter, come back: "
                    "its recipient is dead.")
            if not can_carry_letter(conn, player_id)[0] and _desk_overflow(
                    conn, l, player_id, "Your satchel is full — the courier leaves the letter on your desk.",
                    "My satchel was full; a courier left a sealed letter on my desk.", events_out):
                return True
            _deliver_hand(conn, l, now_min, events_out, to_player=True,
                          line=line)
            return True
    return False


def letter_room_flags(blob_str, pid):
    """What a room's payload says of a letter lying in it: {"sealed", "to_you",
    "urgent"}, or None when the blob is not a letter."""
    b = _parse_blob(blob_str)
    if b is None:
        return None
    return {"sealed": (b.get("state") or "") not in ("read", "replied", "ignored"),
            "to_you": b.get("recipient_cid") == pid,
            "urgent": bool(b.get("urgent"))}


def _is_urgent(letter):
    return bool(letter.get("urgent"))


def _carry_held(conn, now):
    """R4-P8: before any release of a held opening letter, the pace gets its say. The post's tick
    runs BEFORE the lord's day pass (finance_elbow.sweep_holds), so a hold that ran out in a time
    jump (13:30 -> 15:30) on a spent day would reach the desk first; ask the elbow to carry it."""
    try:
        from db import finance_elbow
        finance_elbow._carry_letters(conn, int(now))
    except Exception as exc:
        print(f"[post] held letter carry skipped: {exc}")


def _held(letter, now):
    """A letter its bearer still holds back (the steward on day one): it is
    not the post's to deliver until `held_until` (game minute) has passed."""
    return bool(letter.get("held_for")) and int(
        letter.get("held_until") or 0) > now


PLOT_KEYS = ("plot_invite_ids", "plot_reply", "plot_warning")


def is_plot_mail(letter):
    return any(letter.get(k) for k in PLOT_KEYS)


BLACKMAIL_KEYS = ("blackmail_demand", "blackmail_reply")


def is_blackmail_mail(letter):
    """A letter carrying a blackmail demand or its answer (C7). Its seal is its
    secret (listings show nothing until it is broken); an NPC's reading of it is
    settled by db/blackmail.py, never by the generic reply lane."""
    return any(letter.get(k) for k in BLACKMAIL_KEYS)


# "divorce_escrow" (marriage under strain P1, db/marriage_end.py): the coin a divorce / a put-aside sends
# across forts rides a sealed instrument letter exactly as a traitor's price does - the road, the nook, a
# dead recipient, a stolen letter and the lord's seal all treat it as betray-class mail.
BETRAY_KEYS = ("betray_offer", "betray_pay", "divorce_escrow")


def is_betray_mail(letter):
    """A letter carrying a sold secret (betray_offer) or the buyer's payment (betray_pay) (C8).
    It is settled by db/plot_betray.py, never by the generic reply lane."""
    return any(letter.get(k) for k in BETRAY_KEYS)


def _betray_letter_event(conn, letter, cid, now_min):
    """Hand a betray letter to db/plot_betray.on_letter_delivered (reached / paid / snooped). Never raises."""
    if not (is_betray_mail(letter) and cid):
        return None
    try:
        from db import plot_betray
        return plot_betray.on_letter_delivered(conn, letter, cid, now_min)
    except Exception as exc:
        print(f"[post] betray letter skipped: {exc}")
        return None


def _blackmail_letter_event(conn, letter, cid, now_min):
    """Hand a blackmail letter to db/blackmail.on_letter (reached / returned /
    snooped). Never raises."""
    if not (is_blackmail_mail(letter) and cid):
        return None
    try:
        from db import blackmail
        return blackmail.on_letter(conn, letter, cid, now_min)
    except Exception as exc:
        print(f"[post] blackmail letter skipped: {exc}")
        return None


def unwritten(conn, letter):
    """A plot letter an NPC is to write to the LORD and whose words the model
    has not yet drafted (db/word.py plot_letter_pass). NO CANNED VOICE: it waits
    in the nook - the post does not carry it - until the body is written; with
    no model it waits for ever. A letter between two NPCs has no reader, rides
    as a sealed packet, and a player's own letter carries his words (or none).

    A SOUL-VOICED letter minted with a `draft` (a letter home, a love letter:
    db/word.py draft pass) waits the same way, whoever reads it."""
    if letter.get("draft") and not letter.get("body")             and not letter.get("body_waived"):
        return True
    if letter.get("origin") != "instrument" or letter.get("body")             or letter.get("body_waived") or not is_plot_mail(letter):
        return False
    return bool(letter.get("recipient_cid"))         and letter.get("recipient_cid") == _player_id(conn)


def _bearer_label(conn, pid, bearer_cid):
    """The bearer as the lord knows them (never a name he has not learned)."""
    try:
        from db import name_knowledge
        if not name_knowledge.knows_name(conn, pid, bearer_cid):
            return "a member of your household"
    except Exception as exc:
        print(f"[post] bearer name check skipped: {exc}")
    return _name_of(conn, bearer_cid)


def deliver_by_hand(conn, letter_id, pid, bearer_cid, now_min, events_out=None):
    """A NAMED bearer (the steward on day one) puts the letter into the
    lord's hand: same effect as deliver_courier_hand (letter in his hand,
    delivered_hand, held_for cleared) but the narration and journal name the
    bearer, not a courier."""
    for l in all_letters(conn):
        if l.get("id") != letter_id:
            continue
        who = _bearer_label(conn, pid, bearer_cid)
        if l.get("state") == "delivered_hand":
            return True
        if not can_carry_letter(conn, pid)[0] and _desk_overflow(
                conn, l, pid, f"Your satchel is full — {who} sets the sealed letter on your desk.",
                f"My satchel was full; {who} left a sealed letter on my desk.", events_out):
            return True
        _give_item(conn, l["id"], l["recipient_cid"])
        set_state(conn, l, "delivered_hand", drop_room="", held_for="",
                  held_until=0)
        if events_out is not None:
            events_out.insert(0, f"{who} puts a sealed letter into your hand.")
        _player_journal(conn, l, f"{who} put a sealed letter into my hand.")
        return True
    return False


def deliver_chamber_fallback(conn, letter_id, player_id, events_out=None):
    """Fallback delivery to the lord's chamber when the courier cannot
    physically reach the player (arrival-polish Phase 2 guarantee)."""
    for l in all_letters(conn):
        if l.get("id") == letter_id:
            if l.get("state") in ("delivered_hand", "delivered_room"):
                return True
            if _petition_void(conn, l, player_id):
                return False
            bed = _bed_of(conn, player_id)
            if bed:
                # The letter lies on his bed; nobody announces it across the
                # keep (2026-09-23) — he finds it there.
                _deliver_room(conn, l, bed, events_out)
                _player_journal(conn, l, "A sealed letter waits in my chamber.")
                return True
    return False


def _collect(conn, letter, now):
    """An NPC picks their letter up off the chamber furniture. A returned
    letter is simply taken back and read — nobody answers their own hand.
    If someone else took it first (drama custody, a thief), the blob
    follows the world: the letter is purloined, not teleported back."""
    at = _one(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->"
                    "(r:LocationNode) RETURN r.id", {"i": letter["id"]})
    if not at or at[0] != letter.get("drop_room"):
        set_state(conn, letter, "purloined")
        if letter.get("matter_answers"):
            # the lord's answers it carried will never land: back on his docket
            try:
                from db import matter_post
                matter_post.on_letter_lost(conn, letter, "purloined")
            except Exception as exc:
                print(f"[post] matter answers on purloin skipped: {exc}")
        if is_blackmail_mail(letter):
            # stolen off the furniture: it will never arrive; the demand does not hang (C7)
            try:
                from db import blackmail
                blackmail.on_letter_purloined(conn, letter, now)
            except Exception as exc:
                print(f"[post] blackmail purloin skipped: {exc}")
        _betray_purloined(conn, letter, now)
        return
    if letter.get("matter_answers") and not letter.get("returned")             and _is_dead(conn, _delivery_target(letter)):
        # the lord's answers by letter never settle on a corpse (bf1104): it turns round and
        # _return_to_sender puts the matters back on his docket
        _return_to_sender(conn, letter)
        return
    if is_betray_mail(letter) and _is_dead(conn, _delivery_target(letter)):
        # C8 r2: coin and secrets never land on a corpse. A payment whose seller died turns round (the escrow
        # comes home to the buyer when it lands there); a returned letter whose sender is dead is closed.
        if letter.get("returned"):
            _betray_letter_event(conn, letter, letter.get("sender_cid"), now)
            set_state(conn, letter, "ignored", drop_room="")
        else:
            _return_to_sender(conn, letter)
        return
    if letter.get("matter_answers") and not letter.get("returned"):
        from db import matter_post      # an order is not collected from the bed of an officer who is abroad: it waits
        if matter_post.order_waits(conn, letter, _delivery_target(letter)):
            return
    try:        # cases C6b: delivered under the spymaster's read (a letter is copied once)
        from db import officer_missions as _om
        _om.read_letters_hook(conn, letter, now)
    except Exception as exc:
        print(f"[post] letters read hook skipped: {exc}")
    _give_item(conn, letter["id"], _delivery_target(letter))
    if letter.get("returned"):
        _betray_letter_event(conn, letter, _delivery_target(letter), now)   # settles / refunds first (C8)
        set_state(conn, letter, "read", drop_room="")
        _blackmail_letter_event(conn, letter, _delivery_target(letter), now)
        return
    set_state(conn, letter, "collected", drop_room="")
    _made_known_to(conn, letter, _delivery_target(letter), now)
    _receive_memory(conn, letter, now)


def _betray_purloined(conn, letter, now):
    """A sold secret stolen off its road never reaches the buyer (C8): the plot is found out. Never raises."""
    if not is_betray_mail(letter):
        return
    try:
        from db import plot_betray
        plot_betray.on_letter_purloined(conn, letter, now)
    except Exception as exc:
        print(f"[post] betray purloin skipped: {exc}")


def _player_journal(conn, letter, text):
    try:
        import player_api
        pid = _player_id(conn)
        if pid:
            player_api._write_player_memory(
                pid, text, about_id=letter.get("sender_cid"),
                dedup_key=f"ltr_recv_{letter['id']}")
    except Exception as exc:
        print(f"[post] journal skipped: {exc}")


def _return_to_sender(conn, letter):
    """The recipient is dead: the letter turns around and carries the news."""
    letter["returned"] = True
    if letter.get("matter_answers"):
        # the lord's answers it carried never reached their soul: back on his
        # docket at once (db/matter_post.py)
        try:
            from db import matter_post
            matter_post.on_letter_lost(conn, letter, "returned")
        except Exception as exc:
            print(f"[post] matter answers on return skipped: {exc}")
    # C8 r3: a cross-holding letter's from_place is overwritten with the place it landed at, so a plain swap left
    # from == to == here and the letter sat forever. It turns round AT here and rides home to where its sender
    # lives now; and it goes back into that place's nook (where a rider takes mail from), not left on the dead
    # man's bed - else _betray_taken_from_nook reads it as lifted from the nook.
    here = letter.get("from_place") or letter.get("to_place") or ""
    home = ""
    try:
        home = place_of_char(conn, letter.get("sender_cid")) or ""
    except Exception:
        home = ""
    if not home or home == here:
        old_from, old_to = letter.get("from_place", ""), letter.get("to_place", "")
        if old_from and old_to and old_from != old_to:
            here, home = old_to, old_from     # legacy shape: the swap, the letter has not landed yet
        else:
            home = here
    letter["from_place"], letter["to_place"] = here, home
    if home != here:
        nook = post_nook(conn, here)
        if nook:
            _place_item(conn, letter["id"], nook)
    set_state(conn, letter, "queued", courier_cid="", drop_room="")


def _delivery_target(letter):
    """Who the courier hands this to: the recipient — or, for a returned
    letter, the original sender getting it back."""
    return (letter["sender_cid"] if letter.get("returned")
            else letter["recipient_cid"])


# ---------------------------------------------------------------------------
# The bubble round (on_tick) — a visible courier walks the fort
# ---------------------------------------------------------------------------

_round_state = {"last": -10**9}


def _travelling(conn):
    try:
        import tick_engine
        from db.journey_runtime import travelling_cids
        out = set(travelling_cids(tick_engine._load_journeys(hydrate=False)))
    except Exception:
        out = set()
    # a herald out on a cry (db/herald.py) is away: ROLE_SYNONYMS reads a herald
    # as a courier, and he must not be picked for a mail run or a round
    try:
        from db import herald
        out |= herald.riding_cids(conn)
    except Exception:
        pass
    return out


def _fort_staff(conn, fort_id):
    """[(cid, roles)] for everyone of the place: anchored at the node itself
    (fresh hires await the re-homing pass there) or housed under its
    structures — the household _residents contract."""
    out = {}
    for cid, roles in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $fid}) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.roles", {"fid": fort_id}):
        out[cid] = roles
    for cid, roles in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character) "
            "WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.roles", {"fid": fort_id}):
        out[cid] = roles
    for cid, roles in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
            "WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.roles", {"fid": fort_id}):
        out[cid] = roles
    return list(out.items())


def _round_runner(conn, fort_id, away):
    """The soul who walks this round: the first courier at home, else the
    first deputy down DEPUTY_ROLES. None skips the round entirely."""
    from db.household_generator import role_key_of
    staff = [(cid, role_key_of(roles or [])) for cid, roles in
             _fort_staff(conn, fort_id)]
    couriers = sorted(c for c, k in staff if k == "courier" and c not in away)
    if couriers:
        return couriers[0]
    for want in DEPUTY_ROLES:
        pool = sorted(c for c, k in staff if k == want and c not in away)
        if pool:
            return pool[0]
    return None


def _locate_in_fort(conn, fort_id, cid, hour, day_key, now=None):
    """The courier knows the household's rhythms: the schedule oracle IS
    his knowledge. None = unreachable this hour (asleep, staged away).
    Asleep is the household's night for the DATE (room lighting epic) —
    read off `now` (the absolute minute): this pass's `day_key` is a day
    ORDINAL, not an ISO date, so it cannot name the season."""
    import world_clock
    if now is not None:
        _night_date = world_clock.split_tick(now)[0]
    else:
        _night_date = day_key
    if world_clock.household_night_hour(_night_date, hour):
        return None
    try:
        from db.household_generator import role_key_of
        from db.schedule_model import build_castle_pools, castle_room_target
        from db import drama_engine
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                   {"id": cid})
        by_role, chambers = build_castle_pools(conn, fort_id)
        if not by_role:
            return None
        try:
            overrides = drama_engine.live_overrides(conn, fort_id)
        except Exception:
            overrides = {}
        # The oracle is handed the ISO date too (code review A1): the
        # ordinal made its `_abed` fall back to 21-06, so a summer 21:00
        # sent the letter to an empty bedchamber — and the castle pass
        # itself keys the day by the ISO date, which is what he knows.
        _oracle_day = (_night_date.isoformat()
                       if hasattr(_night_date, "isoformat") else day_key)
        return castle_room_target(
            cid, role_key_of((row[0] if row else None) or []), hour,
            _oracle_day, by_role, chambers, _bed_of(conn, cid),
            overrides=overrides)
    except Exception:
        return None


def on_tick(conn, fort_id, locations, events_out):
    """The bubble fort's courier round + collect pass. Cheap early-outs:
    one letter scan, a clock throttle, and working hours."""
    if not POST_ENABLED:
        return
    now = _now_abs(conn)
    if now - _round_state["last"] < ROUND_GAP_MIN:
        return
    hour = (now % 1440) // 60
    if not (ROUND_HOURS[0] <= hour < ROUND_HOURS[1]):
        return
    _round_state["last"] = now
    drain_pending_replies(conn)
    _carry_held(conn, now)
    letters = _active(all_letters(conn))
    if not letters:
        return
    day_key = str(now // 1440)
    away = _travelling(conn)
    pid = _player_id(conn)

    # 1. Collect pass: souls standing where their letter waits pick it up.
    for l in letters:
        if l.get("state") != "delivered_room" or _delivery_target(l) == pid:
            continue
        if locations.get(_delivery_target(l)) == l.get("drop_room"):
            _collect(conn, l, now)

    # 2. The courier round: local mail out of the nook and into hands.
    nook = post_nook(conn, fort_id)
    local = [l for l in letters if l.get("state") == "queued"
             and l.get("from_place") == fort_id
             and l.get("to_place") in ("", fort_id)
             and not _held(l, now) and not unwritten(conn, l)]
    if not local:
        return
    runner = _round_runner(conn, fort_id, away)
    if runner is None:
        return
    # THE DOOR LAW (doors epic WP2): a runner locked in where he stands
    # carries nothing anywhere. The round waits — the letters stay queued in
    # the nook for the next round, rather than a cell's walls being walked
    # through or the post being dropped on a bed by nobody.
    try:
        from db import door_locks as _dl_post
        _rroom = locations.get(runner)
        if _rroom and _dl_post.shut_in(conn, runner, _rroom, now, locations):
            print(f"[post] runner {runner} is shut in {_rroom}; the round waits")
            return
    except Exception as exc:
        print(f"[post] runner shut-in check skipped: {exc}")
    runner_name = _name_of(conn, runner)
    delivered_hand_to_player = False
    try:
        at_seat = bool(pid) and place_of_char(conn, pid) == fort_id
    except Exception as exc:
        print(f"[post] seat check skipped: {exc}")
        at_seat = False
    for l in sorted(local, key=lambda x: x.get("sent_minute", 0))[:ROUND_BATCH]:
        target = _delivery_target(l)
        if target == pid and _petition_void(conn, l, pid):
            continue
        if _is_dead(conn, target):
            if l.get("returned"):
                _betray_letter_event(conn, l, l.get("sender_cid"), now)   # the escrow comes home (C8)
                set_state(conn, l, "ignored")  # both ends dead: the fire
            else:
                _return_to_sender(conn, l)
            continue
        if target == pid and at_seat and not _is_urgent(l):
            # URGENT letters (blob `urgent`) skip the desk: they take the
            # walk-up path below, a hand to a hand.
            # THE DESK (2026-10-19): at his own seat a lord's mail lies on his
            # writing desk, in the keep or out of it. No courier hunts him; he
            # gathers it when he chooses.
            desk = desk_room_of(conn, pid)
            if desk:
                _deliver_room(conn, l, desk, events_out)
                _player_journal(conn, l, "A sealed letter waits on my desk.")
            continue
        if target == pid:
            room = locations.get(pid)
            sneaking = False
            try:
                from db import sneak_state
                sneaking = sneak_state.is_sneaking(conn, pid)
            except Exception:
                pass
            if room and not sneaking and _room_in_place(conn, room, fort_id):
                from db import opening_pace
                if not _is_urgent(l):       # an urgent letter is never paced (as urgent word is not)
                    if not opening_pace.gate(conn, now):
                        continue    # the opening pace: the courier keeps it queued for a day with a visit
                    opening_pace.staged(now)    # spent when the courier puts it in his hand (deliver_courier_hand)
                # Phase 2 (arrival-polish): no teleport — the runner starts from
                # where he stands. The letter goes in transit carried by the runner.
                _give_item(conn, l["id"], runner)
                set_state(conn, l, "in_transit", courier_cid=runner)
                try:
                    from db import idle_engine as ie
                    from db import drama_engine as de
                    from db import errand_engine as ee
                    # NO CANNED OPENING (2026-09-23): the courier says it in
                    # his own words — `why` is the fact, the opening writer
                    # voices it. The sender is named as the LORD knows them
                    # (the seal shows the hand; the courier leaks no name).
                    why = _courier_why(conn, l, pid)
                    roster = de._load_roster(conn, fort_id)
                    runner_m = next((m for m in roster if m["cid"] == runner), None)
                    runner_name = runner_m["name"] if runner_m else _name_of(conn, runner)
                    ie._begin_search(conn, fort_id, runner, runner_name,
                                     {"is_player": True, "name": "the lord"},
                                     {"opening": None, "why": why,
                                      "flags": {"courier_letter": True, "letter_id": l["id"]}},
                                     locations, roster, pid, events_out, now)
                    ee._instant_first_step(conn, fort_id, runner, locations,
                                           roster, pid, events_out, now)
                except Exception as exc:
                    print(f"[post] courier search launch skipped: {exc}")
                delivered_hand_to_player = True
            else:
                bed = _bed_of(conn, pid)
                if bed:
                    # On his bed, unannounced (2026-09-23): he finds it there.
                    _deliver_room(conn, l, bed, events_out)
                    _player_journal(conn, l,
                                    "A sealed letter waits in my chamber.")
            continue
        if target in away or _order_waits(conn, l, target):
            # an away officer's mail waits on his bed; an ORDER letter also when he is abroad in a way `away` does not
            # know (an envoy, a host, a sitting, a visit, a mission): by hand it would reach delivered_hand, where
            # matter_post._deliver_orders declines to act and the order is lost when he replies
            bed = _bed_of(conn, target)
            if bed:
                _deliver_room(conn, l, bed, events_out)
            continue
        room = _locate_in_fort(conn, fort_id, target, hour, day_key, now=now)
        if room:
            # A PLACEMENT still (walk-only epic, OPEN_ITEMS: a walking delivery
            # needs an in-transit letter state and an arrival handler), but
            # never behind a bolt: sealed -> the letter waits, the next round
            # retries.
            try:
                from db import door_locks as _dl_p
                if runner in locations and _dl_p.sealed_against(
                        conn, runner, room, now, locations):
                    print(f"[post] letter {l.get('id')} waits: {room} is "
                          "sealed against the courier")
                    continue
            except Exception as _spx:
                print(f"[post] courier seal check skipped: {_spx}")
            if runner in locations:
                locations[runner] = room
            if l.get("returned"):
                # The sender gets their own letter back; nobody answers it.
                # (No line: the lord does not watch another's mail.)
                _give_item(conn, l["id"], target)
                _betray_letter_event(conn, l, target, now)
                set_state(conn, l, "read", drop_room="")
                _blackmail_letter_event(conn, l, target, now)
            else:
                _deliver_hand(conn, l, now, events_out)
        else:
            bed = _bed_of(conn, target)
            if bed:
                _deliver_room(conn, l, bed, events_out)

    # Safety sweep: an in-transit letter whose courier is no longer searching
    # or approaching the player falls back to the chamber so no letter is ever lost.
    for l in letters:
        if l.get("state") == "in_transit" and _delivery_target(l) == pid:
            courier = l.get("courier_cid")
            try:
                from db import idle_engine as _ie_sw
                has_search = bool((_ie_sw._notes.get(courier) or {}).get("search"))
                has_approach = any(rec.get("cid") == courier for rec in _ie_sw._live_approaches.values())
            except Exception:
                has_search, has_approach = False, False
            if not has_search and not has_approach:
                deliver_chamber_fallback(conn, l["id"], pid, events_out)

    # Phase 2 (arrival-polish): do not relocate the runner back to the post nook
    # while his search or approach beat is still live (the defect that left the
    # client with no live body to walk up to). Walk-only epic: also keep the
    # runner on foot while a delivery goto is active.
    search_or_approach_live = False
    try:
        from db import idle_engine as ie
        search_or_approach_live = (
            bool((ie._notes.get(runner) or {}).get("search"))
            or bool((ie._notes.get(runner) or {}).get("goto"))
            or any(rec.get("cid") == runner for rec in ie._live_approaches.values())
        )
    except Exception:
        pass
    if runner in locations and nook and not search_or_approach_live and not delivered_hand_to_player:
        from db import idle_engine
        idle_engine.send_to(
            conn, fort_id, runner, runner_name, nook, "the post nook",
            locations, now, why="courier_return")  # the round ends back at the nook


def _room_in_place(conn, room_id, place_id):
    return bool(_one(
        conn,
        "MATCH (p:LocationNode {id: $pid})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode {id: $rid}) RETURN r.id LIMIT 1",
        {"pid": place_id, "rid": room_id})) or room_id == place_id


# ---------------------------------------------------------------------------
# The daily pass — the rest of the world, and the riders between
# ---------------------------------------------------------------------------

def daily_pass(conn, today_ord, events_out):
    """Once per game day (cursor-guarded): remote delivery, dispatch,
    dead-courier requeue, and the remote reply window."""
    if not POST_ENABLED:
        return
    st = _load_state(conn)
    if st.get("cursor_day", 0) >= today_ord:
        return
    st["cursor_day"] = today_ord
    st = _counters(st, today_ord)
    _save_state(conn, st)

    drain_pending_replies(conn)
    _carry_held(conn, _now_abs(conn))
    letters = _active(all_letters(conn))
    if not letters:
        return
    now = _now_abs(conn)

    # One failing step must not starve the next (a throw in the requeue or the remote service used to skip the
    # dispatch silently): each has its own try and its own print.
    for name, step in (("requeue", lambda: _requeue_dead_couriers(conn, letters)),
                       ("remote service", lambda: _remote_service(conn, letters, now, today_ord, events_out)),
                       ("dispatch", lambda: _dispatch_all(conn, letters, now, events_out))):
        try:
            step()
        except Exception as exc:
            print(f"[post] daily pass {name} failed: {exc}")
    try:
        _remote_replies(conn, today_ord, now)
    except Exception as exc:
        print(f"[post] remote replies skipped: {exc}")
    try:
        _word_from_afar(conn, today_ord)
    except Exception as exc:
        print(f"[post] word from afar skipped: {exc}")


def _word_from_afar(conn, today_ord):
    """Rarely, a name the player knows writes to them unprompted — court
    news through the full cross-holding pipeline. Deterministic roll,
    drama-cap-gated at the mint (letters epic M6)."""
    if _crc(f"afar|{today_ord}") % 100 >= 3:
        return
    pid = _player_id(conn)
    if not pid:
        return
    my_place = place_of_char(conn, pid)
    cands = []
    for (bcid,) in _rows(
            conn,
            "MATCH (p:Character {id: $p})-[:KNOWS_NAME]->(b:Character)"
            "-[:HOLDS_TITLE]->(:TitleNode) "
            "WHERE coalesce(b.is_dead, false) = false "
            "RETURN DISTINCT b.id LIMIT 24", {"p": pid}):
        place = place_of_char(conn, bcid)
        if place and place != my_place:
            cands.append(bcid)
    if not cands:
        return
    sender = sorted(cands)[_crc(f"afar_pick|{today_ord}") % len(cands)]
    # NO CANNED BODY (2026-09-23): what the sender has to say is composed as
    # FACTS — their own open door, their wish to hear the lord's news, or the
    # war they hear of — and the word door's drafter writes the letter in
    # their voice (db/word.py). No voice, no letter.
    s_place = place_of_char(conn, sender)
    s_where = (_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                    {"id": s_place}) or [None])[0] if s_place else None
    from db import word
    who = word.tok(sender)
    offers = (
        [f"{who} thinks often of the lord's county and would have the lord "
         f"know that all stands well at {s_where or 'their hall'}."],
        [f"{who} has heard talk of doings in the lord's part of the realm "
         f"and would have the truth of it from the lord."],
        [f"{who} would welcome the lord at their table at "
         f"{s_where or 'their hall'}, if the lord's roads are open."],
    )
    facts = offers[_crc(f"afar_body|{today_ord}") % len(offers)]
    # In wartime, distant friends write of the war instead (war epic M2b
    # texture) — only wars whose word has had time to travel, keyed rolls,
    # graceful fall-through on any world without the war schema.
    try:
        from db import war_engine
        talk = []
        for w in war_engine.active_wars(conn):
            if w["status"] != "raging":
                continue
            det = war_engine._det(w["detail"])
            if int(det.get("delivery_day") or 0) + 3 > today_ord:
                continue
            a = war_engine._strip(det.get("atk_name", ""))
            b = war_engine._strip(det.get("def_name", ""))
            talk.append([f"{a} has taken up arms against {b}; it is all the "
                         f"talk at {who}'s table."])
        if talk and _crc(f"afar_war|{today_ord}") % 2 == 0:
            facts = talk[_crc(f"afar_body|{today_ord}") % len(talk)]
    except Exception:
        pass
    word.send_word(conn, facts=facts, subjects=[sender], origin_id=s_place,
                   scope=word.FAR, kind="afar", sender=sender,
                   at_minute=today_ord * 1440 - word.FAR_WRITE_DELAY_MIN
                   + 10 * 60)


def _requeue_dead_couriers(conn, letters):
    """A dead courier's satchel goes back to the origin nook."""
    for l in letters:
        if l.get("state") != "in_transit":
            continue
        courier = l.get("courier_cid")
        if courier and _is_dead(conn, courier):
            nook = post_nook(conn, l.get("from_place"))
            if nook:
                _place_item(conn, l["id"], nook)
            set_state(conn, l, "queued", courier_cid="")


def _bubble_fort():
    try:
        from db import drama_engine
        return drama_engine.BUBBLE_FORT.get("id")
    except Exception:
        return None


def _remote_service(conn, letters, now, today_ord, events_out):
    """Mail beyond the bubble: queued local letters drop at the recipient's
    bed; drops that have sat overnight are collected (the recipient slept
    beside them — true everywhere, bubble included). Deterministic, no
    oracle theatre — nobody is watching.

    The lord's own mail (2026-10-19): while he is away, mail addressed to his
    SEAT lies on his writing desk; a letter stranded at a keep he has ridden
    on from is re-addressed to his seat and rides home; the steward forwards
    URGENT letters to the keep he is lodged at."""
    from db import council_session as _cs_pe
    bubble = _bubble_fort()
    pid = _player_id(conn)
    with _cs_pe.read_memo():
        for l in letters:
            state = l.get("state")
            if state == "queued":
                if _held(l, now) or unwritten(conn, l):
                    continue  # its bearer has it yet (day-one account) / its words are not drafted
                fp, tp = l.get("from_place"), l.get("to_place")
                if tp and tp != fp:
                    continue  # cross-holding: the dispatcher's job
                target = _delivery_target(l)
                if target == pid and pid:
                    if not l.get("returned"):
                        try:
                            _lord_mail_away(conn, l, pid, fp, bubble, now,
                                            events_out)
                        except Exception as exc:
                            print(f"[post] lord's mail away skipped: {exc}")
                    continue  # otherwise the visible round owns the lord's mail
                if fp and fp == bubble:
                    # Same-fort mail in the bubble fort is walked by on_tick during
                    # live play, but sleeping/jumping days (keep_bed, end-scene, span)
                    # bypasses on_tick. Once a queued NPC letter has crossed into a
                    # new day, let the daily pass deliver it so it never strands.
                    sent_min = int(l.get("sent_minute") or 0)
                    if sent_min and today_ord <= sent_min // 1440:
                        continue  # the visible round owns the bubble on the day it was sent
                if _is_dead(conn, target):
                    if l.get("returned"):
                        _betray_letter_event(conn, l, l.get("sender_cid"), now)   # the escrow comes home (C8)
                        set_state(conn, l, "ignored")
                    else:
                        _return_to_sender(conn, l)
                    continue
                bed = _bed_of(conn, target)
                if bed:
                    _deliver_room(conn, l, bed, events_out)
                elif l.get("returned"):
                    _give_item(conn, l["id"], target)
                    _betray_letter_event(conn, l, target, now)
                    set_state(conn, l, "read", drop_room="")
                    _blackmail_letter_event(conn, l, target, now)
                else:
                    # An unmaterialized keep has no chambers to drop it in —
                    # the letter simply finds them at their hall. Nobody is
                    # watching; the fiction holds and the mail keeps moving.
                    if _order_waits(conn, l, target):
                        continue        # an order never reaches the hand of an officer who is abroad: it stays queued
                    _deliver_hand(conn, l, _now_abs(conn), events_out)
            elif state == "delivered_room" and _delivery_target(l) != pid \
                    and now - int(l.get("delivered_minute") or 0) >= 720:
                _collect(conn, l, now)


def _lord_mail_away(conn, l, pid, fp, bubble, now, events_out):
    """One queued local letter to the lord, handled by the daily pass. Does
    nothing while he stands at the keep the letter waits in (the visible
    round, or the desk, is his), or where he cannot be placed."""
    from db import word
    seat = place_of_char(conn, pid)
    where = word.lord_place(conn, pid)
    # bf1107 F-LETTER-1 (user 11-06 'I want to see all letters that come in'): during a SPAN the
    # live courier round (on_tick) is suspended, so a letter for a lord who is at home would sit
    # 'queued' for every day of the span - no wake, nothing in the chronicle. While the days turn,
    # the daily pass is the only mail round: the desk is where it goes, urgent mail too.
    from db import needs as _needs
    _span = bool(getattr(_needs, "SPAN_SUSPEND", False))
    if not seat or not fp or (where == fp and not (_span and fp == seat)):  # bf1107 FX3: a foreign keep's round is his
        return
    if _petition_void(conn, l, pid):
        return
    if fp == seat:
        if _is_urgent(l):
            # The steward forwards urgent mail to the keep he is lodged at:
            # it rides there, and that keep's round walks it up (guest path).
            if where and where != seat:
                if not word._lord_travelling(conn, pid):
                    l["to_place"] = where
                    set_state(conn, l, "queued")
                return
            if not (_span and where == fp):
                return
            # (at home during a span: falls through to the desk)
        desk = desk_room_of(conn, pid)
        if desk:
            _deliver_room(conn, l, desk, events_out)
            _player_journal(conn, l, "A sealed letter waits on my desk.")
        return
    # Stranded at a keep that is not his seat, and he has ridden on: it is
    # re-addressed home and goes into the post (the cross-holding dispatcher).
    if where:
        l["to_place"] = seat
        set_state(conn, l, "queued")


def deliver_same_place_urgent(conn, now=None, events_out=None):
    """During a span, flush same-place urgent dispatches onto the desk STILL SEALED."""
    pid = _player_id(conn) if POST_ENABLED else ""
    if not pid: return []
    from db import word
    seat = place_of_char(conn, pid)
    desk = (desk_room_of(conn, pid) or _bed_of(conn, pid)) if (seat and word.lord_place(conn, pid) == seat) else None
    if not desk: return []
    now, out = (_now_abs(conn) if now is None else int(now)), []
    for l in _active(all_letters(conn)):
        if (l.get("state") == "queued" and _is_urgent(l) and _delivery_target(l) == pid
                and l.get("from_place") == seat and l.get("to_place") == seat
                and not _held(l, now) and not unwritten(conn, l) and not _petition_void(conn, l, pid)):
            _deliver_room(conn, l, desk, events_out); _player_journal(conn, l, "A sealed letter waits on my desk."); out.append(l["id"])
    return out


def _post_runs(conn):
    try:
        import tick_engine
        return [j for j in tick_engine._load_journeys(hydrate=False)
                if str(j.get("kind", "")).startswith("post_")]
    except Exception:
        return []


def _rider_for(conn, place_id, away):
    """Who rides out from this place: a courier (forts) or a postmaster's
    hand (settlements), whoever is home; the round deputy never rides."""
    from db.household_generator import role_key_of
    staff = _fort_staff(conn, place_id)
    couriers = sorted(c for c, roles in staff
                      if role_key_of(roles or []) == "courier" and c not in away)
    if couriers:
        return couriers[-1]  # the second courier rides; the first keeps rounds
    posties = sorted(c for c, roles in staff
                     if any("postmaster" in str(r).lower() for r in (roles or []))
                     and c not in away)
    if posties:
        return posties[-1]
    return _resident_rider(conn, place_id, staff, away)


def _head_household(conn, place_id):
    """The place's head and his household (close kin and anyone sharing his residential house):
    none of them rides as the fallback courier."""
    from db import clergy_gen, reeve_choosing
    heads = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $id}) RETURN c.id",
        {"id": place_id}) if r[0]}
    if not heads:
        return set()
    out = set(heads)
    for h in sorted(heads):
        out |= reeve_choosing.head_kin(conn, h)
    try:
        homes = set()
        for (hid,) in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.home_id ORDER BY c.id",
                {"ids": sorted(heads)}):
            if not hid or hid == place_id:
                continue
            b = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.blob", {"id": hid})
            if not b:
                continue
            if b[0] == "Structure" and clergy_gen._blob(b[1]).get("charter_category") == "Residential":
                homes.add(hid)
            elif b[0] == "Room":
                p = _one(
                    conn,
                    "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) "
                    "WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id",
                    {"id": hid},
                )
                if p and clergy_gen._blob(p[1]).get("charter_category") == "Residential":
                    homes.add(p[0])
        # ...and where he LIVES by the edge: a townsman minted in play has no home_id until the
        # next boot's doctor runs (review 2026-11-12), but his LOCATED_IN is his house
        for (lid, ltype, lblob) in _rows(
                conn,
                "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id IN $ids "
                "RETURN l.id, l.type, l.blob ORDER BY l.id",
                {"ids": sorted(heads)}):
            if ltype == "Structure" and clergy_gen._blob(lblob).get("charter_category") == "Residential":
                homes.add(lid)
            elif ltype == "Room":
                p = _one(
                    conn,
                    "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) "
                    "WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id",
                    {"id": lid},
                )
                if p and clergy_gen._blob(p[1]).get("charter_category") == "Residential":
                    homes.add(p[0])
        if homes:
            addrs = set(homes)
            for (rid,) in _rows(
                    conn,
                    "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                    "WHERE s.type = 'Structure' AND s.id IN $hs AND r.type = 'Room' "
                    "RETURN r.id ORDER BY r.id",
                    {"hs": sorted(homes)}):
                if rid:
                    addrs.add(rid)
            for (cid,) in _rows(
                    conn,
                    "MATCH (c:Character) WHERE c.home_id IN $hs RETURN c.id ORDER BY c.id",
                    {"hs": sorted(addrs)}):
                if cid:
                    out.add(cid)
            for (cid,) in _rows(
                    conn,
                    "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $hs "
                    "RETURN c.id ORDER BY c.id",
                    {"hs": sorted(addrs)}):
                if cid:
                    out.add(cid)
    except Exception:
        pass
    return out


def _resident_rider(conn, place_id, staff, away):
    """A Settlement or Village with no courier and no postmaster (every village: the realm's
    mail moves through a town's post house, a village makes do with the inn's common room; and
    any town not yet peopled by a first visit) sends its letter by one of its own: a living
    adult of the place who is neither away nor its head or his household (Living Towns: the
    reeve's Michaelmas letter, db/reeve_choosing.py). None for a fort or a place nobody else
    lives in."""
    try:
        if not staff:
            return None
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": place_id})
        if not row or row[0] not in ("Settlement", "Village", "Hamlet"):
            return None
        from db import reeves
        head_house = _head_household(conn, place_id)
        ids = sorted(c for c, _roles in staff if c not in away and c not in head_house)
        if not ids:
            return None
        today = reeves._today(conn)
        if today is None:
            return None
        adults = []
        for cid, dob in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids "
                      "RETURN c.id, c.dob ORDER BY c.id",
                {"ids": ids}):
            age = reeves._age_years(dob, today)
            if age is not None and age >= 18:
                adults.append(cid)
        return adults[-1] if adults else None
    except Exception as exc:
        print(f"[post] resident rider skipped for {place_id}: {exc}")
        return None


def _dispatch_all(conn, letters, now, events_out):
    """Cross-holding mail rides: batch by (origin -> destination), one rider
    per origin, MAX_RIDERS_WORLD in the saddle at once."""
    runs = _post_runs(conn)
    riding_origins = {j.get("post_home") for j in runs}
    n_riders = len([j for j in runs if j.get("kind") == "post_run"])
    away = _travelling(conn)

    outbound = {}
    taken = _betray_taken_from_nook(conn, letters, now)
    for l in letters:
        if l.get("state") != "queued" or unwritten(conn, l) or l.get("id") in taken:
            continue
        fp, tp = l.get("from_place"), l.get("to_place")
        if not fp or not tp or fp == tp:
            continue
        outbound.setdefault((fp, tp), []).append(l)

    for (fp, tp), batch in sorted(outbound.items()):
        if n_riders >= MAX_RIDERS_WORLD or fp in riding_origins:
            continue
        rider = _rider_for(conn, fp, away)
        if rider is None:
            continue
        if _dispatch_rider(conn, fp, tp, rider, batch, now, events_out):
            riding_origins.add(fp)
            n_riders += 1


def _betray_taken_from_nook(conn, letters, now):
    """C8: a queued sold-secret letter taken out of its sender's nook before the rider leaves (a snoop, a thief)
    never rides - the post does not teleport a stolen letter onto its courier. It is purloined (the plot is found out)
    and its ids returned. Plain mail is untouched. One batched read."""
    # OPEN_ITEMS L1812: a letter carrying matter answers lifted from the nook is purloined too
    cand = [l for l in letters if l.get("state") == "queued"
            and (is_betray_mail(l) or l.get("matter_answers"))]
    if not cand:
        return set()
    try:
        at = {str(r[0]): str(r[1]) for r in _rows(
            conn, "MATCH (i:ItemNode)-[:ITEM_AT]->(r:LocationNode) WHERE i.id IN $ids RETURN i.id, r.id ORDER BY i.id",
            {"ids": [l["id"] for l in cand]})}
        own = {(str(r[0]), str(r[1])) for r in _rows(
            conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode) WHERE i.id IN $ids RETURN i.id, c.id",
            {"ids": [l["id"] for l in cand]})}
    except Exception:
        return set()
    out = set()
    for l in cand:
        nook = post_nook(conn, l.get("from_place")) if l.get("from_place") else None
        if nook and at.get(l["id"]) != nook:
            if not is_betray_mail(l) and (l["id"], str(l.get("sender_cid") or "")) in own:
                # its own writer took it back: not stolen, but unsent - it never rides
                set_state(conn, l, "ignored")
                from db import matter_post
                matter_post.on_letter_lost(conn, l, "ignored")
                out.add(l["id"])
                continue
            set_state(conn, l, "purloined")
            if l.get("matter_answers"):   # answers or orders it carried: free them (matter_post)
                from db import matter_post
                matter_post.on_letter_lost(conn, l, "purloined")
            if is_betray_mail(l):
                _betray_purloined(conn, l, now)
            out.add(l["id"])
    return out


BORDER_INTERCEPT_P = 0.12  # C8: a clandestine rider across a war-closed border is caught this often (keyed)


def _slip_closed_border(conn, batch, now):
    """C8: sold-secret mail may be smuggled across a war-closed border, at a keyed 12% catch per letter. The
    caught ones are seized (purloined, the plot is found out) and leave the batch. -> the letters that go on."""
    go = []
    for l in batch:
        if _crc(f"border|{l['id']}|{now // 1440}") % 100 < int(BORDER_INTERCEPT_P * 100):
            set_state(conn, l, "purloined")
            if l.get("matter_answers"):   # answers or orders it carried: free them (matter_post)
                from db import matter_post
                matter_post.on_letter_lost(conn, l, "purloined")
            _betray_purloined(conn, l, now)
        else:
            go.append(l)
    return go


def _local_delivery_minute(place_id, t):
    """The absolute minute mail that is queued as LOCAL mail at `place_id`
    at minute `t` lands in a hand or on a bed. The bubble fort's visible round
    walks 08:00-19:00 about every ROUND_GAP_MIN; every other place is served
    by the next daily pass (game midnight)."""
    day_start = (t // 1440) * 1440
    if place_id and place_id == _bubble_fort():
        hr = (t % 1440) // 60
        if hr < ROUND_HOURS[0]:
            return day_start + ROUND_HOURS[0] * 60
        if t + ROUND_GAP_MIN < day_start + ROUND_HOURS[1] * 60:
            return t + ROUND_GAP_MIN
        return day_start + 1440 + ROUND_HOURS[0] * 60
    # the next pass strictly after t: at t == midnight that day's _remote_service has already
    # run (daily_pass serves before it dispatches), so mail landing then waits a day
    return (t // 1440 + 1) * 1440


def estimate_days(conn, from_place, to_place, now_min):
    """READ-ONLY. Whole game days (by the calendar, from the day of sending)
    until a letter sealed at `now_min` in `from_place` is in the hands of
    someone at `to_place`. No road route = next door, as _dispatch_rider does.

    The same places the real mail goes through: local mail rides the courier
    round (bubble fort) or the next daily pass; cross-holding mail waits for
    the next midnight dispatch (_dispatch_all), rides the SAME mounted route
    and day-itinerary the rider is built from (noble_travel._build_trip:
    get_route_between + build_itinerary, a trip of <= 60 riding minutes
    arrives at once), with travel_model.eta_wall_minutes for the wall clock,
    then is local mail at the far end. No rng, no writes, no trip is made.
    It is "about" because chance road events, a war-closed border or
    leaguered road, no rider at home, and a rider still out on the road
    (post_home busy) are not foreseeable.  A recipient who is away is
    reckoned at the place they sleep (place_of_char)."""
    now = int(now_min)
    day = now // 1440
    if not from_place or not to_place or from_place == to_place:
        return _local_delivery_minute(from_place or to_place, now) // 1440 - day
    wall = _road_wall_minutes(from_place, to_place)
    if wall is None:
        # no route: _dispatch_rider's "next door" branch lands the mail at the
        # far nook at once, so say what will really happen, not nothing
        wall = 0
    arrival = (day + 1) * 1440 + wall     # dispatched at the next midnight
    return _local_delivery_minute(to_place, arrival) // 1440 - day


def _road_wall_minutes(from_place, to_place):
    """Wall minutes a post rider spends on the road (0 = hops at once), or
    None when there is no mounted route. Same calls as noble_travel._build_trip;
    it leaves from the midnight dispatch, hence depart clock 0."""
    eng = _route_engine
    if eng is None:
        return None
    try:
        route = eng.get_route_between(from_place, to_place, mode="mounted")
        if not route.get("success"):
            return None
        from db.travel_model import build_itinerary, eta_wall_minutes
        it = build_itinerary(eng, route, "horse", 0)
    except Exception as exc:
        print(f"[post] eta route skipped: {exc}")
        return None
    if it is None or it["riding_minutes"] <= 60:
        return 0
    return int(eta_wall_minutes(it["legs"], 0))


def _dispatch_rider(conn, from_place, to_place, rider, batch, now, events_out, trip_tag=""):
    """Build the post_run journey (the noble_travel trip recipe) and hang
    the letters on it. A road too short for a journey hops instantly."""
    # War epic M8: a leaguer stops the post at the walls — nothing runs
    # in or out of the besieged county. (The postern is the only way, and
    # it is not the post's.)
    try:
        from db import war_leaguer as _wl
        if _wl.place_locked(conn, from_place) \
                or _wl.place_locked(conn, to_place):
            # By mouth, not a toast (2026-09-23), and only when the lord's
            # own letters are the ones kept waiting.
            _post_stopped_word(conn, from_place, batch,
                               "The post cannot ride: the leaguer has closed "
                               "the roads to the walls, and the lord's "
                               "letters wait at the nook.")
            return False
    except Exception:
        pass
    ids = [l["id"] for l in batch]
    # trip_tag: a rider HIRED at the post house (db/post_house.hire_rider) leaves in the day, beside
    # the midnight round's own trip of the same town and day: its id must not collide with it.
    trip_id = f"post_{_crc(from_place):06x}_{now // 1440}{trip_tag}"
    row = None
    try:
        from db import noble_travel
        row = noble_travel._build_trip(
            rider, _name_of(conn, rider), 2, from_place, to_place,
            "post_run", trip_id,
            {"leader": rider, "companions": [], "guards": []}, visit=None)
    except Exception as exc:
        print(f"[post] rider trip build failed: {exc}")
    if row is None:
        # Next door: no journey worth the name — the mail simply arrives.
        dest_nook = post_nook(conn, to_place)
        for l in batch:
            if _plot_road_hazard(conn, l, to_place):
                continue
            if dest_nook:
                _place_item(conn, l["id"], dest_nook)
            l["from_place"] = to_place  # now local mail at the destination
            set_state(conn, l, "queued", courier_cid="")
        return False
    if any(b.get("stance") == "closed" for b in (row.get("borders") or [])):
        # War has shut this road (war epic M4 stance provider). Until 11-04 every plain letter waited at
        # the nook for the whole war, and only the lord's own were ever spoken of (herlote: his sister's
        # reply sat ten days unseen).
        # THE POST RUNS THROUGH A WAR (user 11-04): "there should be no delay getting letters out
        # of a war torn county, because they need letters to get out if they want to call allies
        # or sue for peace". Every letter rides; only sold secrets keep their clandestine slip
        # and its risk (C8). A deliberate closing of the borders is a design of its own
        # (OPEN_ITEMS).
        crossing = [l for l in batch if not is_betray_mail(l)]
        batch = crossing + _slip_closed_border(conn, [l for l in batch if is_betray_mail(l)], now)
        if not batch:
            return False
        ids = [l["id"] for l in batch]
    row["letters"] = ids
    row["post_home"] = from_place
    import tick_engine
    tick_engine.register_journey(row)
    for l in batch:
        _give_item(conn, l["id"], rider)
        set_state(conn, l, "in_transit", courier_cid=rider)
    # No line (2026-09-23): a rider leaving some hall is nothing the lord
    # sees; his letters simply travel.
    return True


def _plot_road_hazard(conn, letter, dest_place):
    """PLOT MAIL ONLY (C5): the road may swallow a letter ('lost' - terminal,
    never delivered) or a watching spymaster at the destination may take it
    ('purloined'; plot_schemes teaches the reader its deeds). Ordinary letters
    skip this entirely. True when the letter went no further."""
    if not is_plot_mail(letter):
        return False
    try:
        from db import plot_schemes
        now = _now_abs(conn)
        haz = plot_schemes.check_plot_mail_road_hazard(
            conn, letter, dest_place, now, now // 1440)
    except Exception as exc:
        print(f"[post] plot mail road hazard skipped: {exc}")
        return False
    if haz not in ("lost", "purloined"):
        return False
    if haz == "lost":
        _detach_item(conn, letter["id"])          # gone with the road, held by no one
    else:
        spy = str(letter.get("purloined_by") or "")
        held = _one(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                          "RETURN c.id ORDER BY c.id LIMIT 1", {"i": letter["id"]})
        if spy and (not held or held[0] == letter.get("courier_cid")):
            _give_item(conn, letter["id"], spy)   # the evidence is in the taker's hand
    return True


def on_rider_arrival(conn, j, events_out):
    """A post_run lands: letters into the destination nook as local mail;
    the return rider scoops up anything waiting to go home. A post_return
    lands: the home nook takes what he carried.

    Returns the return-journey row (or None). The CALLER must add it to the
    ledger — this runs inside _advance_journeys' iteration, and a
    register_journey here would be clobbered when the pass saves its own
    survivor list."""
    kind = str(j.get("kind", ""))
    home = j.get("post_home") or j.get("from")
    here = j.get("to")
    # THE WORD (deed reactions P4): a rider lands with the news he has heard.
    try:
        from db import word_spread
        word_spread.carry(
            conn, (j.get("party") or {}).get("leader") or j.get("char_id"),
            here)
    except Exception as exc:
        print(f"[post] rider's word skipped: {exc}")
    carried = [load_letter(conn, lid) for lid in (j.get("letters") or [])]
    carried = [l for l in carried if l and l.get("state") == "in_transit"]
    nook = post_nook(conn, here)
    for l in carried:
        if _plot_road_hazard(conn, l, here):
            continue
        if nook:
            _place_item(conn, l["id"], nook)
        l["from_place"] = here  # local mail now, wherever it was born
        set_state(conn, l, "queued", courier_cid="")

    if kind != "post_run":
        return None
    # The road home — with the mail that was waiting for it.
    rider = (j.get("party") or {}).get("leader") or j.get("char_id")
    # THE WORD (deed reactions P4): he turns round here the same tick, so
    # what this place is saying goes home with him.
    try:
        from db import word_spread
        word_spread.pick_up(conn, rider, here)
    except Exception as exc:
        print(f"[post] rider's pick-up skipped: {exc}")
    if not rider or _is_dead(conn, rider):
        return None
    homeward = [l for l in _active(all_letters(conn))
                if l.get("state") == "queued" and l.get("to_place") == home
                and l.get("from_place") == here]
    now = _now_abs(conn)
    # C8 r3: the returning rider passes the SAME gates as an outgoing dispatch (_dispatch_all/_dispatch_rider):
    # unwritten letters wait, a betray letter lifted from the nook never rides, an invested leaguer closes the
    # road, and a war-closed border lets only betray mail slip (keyed).
    homeward = [l for l in homeward if not unwritten(conn, l)]
    if homeward:
        taken = _betray_taken_from_nook(conn, homeward, now)
        homeward = [l for l in homeward if l["id"] not in taken]
    try:
        from db import war_leaguer as _wl
        if homeward and (_wl.place_locked(conn, here) or _wl.place_locked(conn, home)):
            homeward = []
    except Exception:
        pass
    trip_id = f"postret_{_crc(here):06x}_{now // 1440}"
    row = None
    try:
        from db import noble_travel
        row = noble_travel._build_trip(
            rider, _name_of(conn, rider), 2, here, home, "post_return",
            trip_id, {"leader": rider, "companions": [], "guards": []},
            visit=None)
    except Exception as exc:
        print(f"[post] return trip build failed: {exc}")
    if row is None:
        # No road home in the ledger: he simply reappears at his post.
        conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                     "(:LocationNode) DELETE r", {"id": rider})
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": rider, "l": home})
        return None
    if homeward and any(b.get("stance") == "closed" for b in (row.get("borders") or [])):
        # the post runs through a war (user 11-04; see _dispatch_rider): only sold secrets slip
        crossing = [l for l in homeward if not is_betray_mail(l)]
        homeward = crossing + _slip_closed_border(conn, [l for l in homeward if is_betray_mail(l)], now)
    row["letters"] = []
    row["post_home"] = home
    for l in homeward:
        row["letters"].append(l["id"])
        _give_item(conn, l["id"], rider)
        set_state(conn, l, "in_transit", courier_cid=rider)
    return row


# ---------------------------------------------------------------------------
# Unanswered mail & the remote reply window (the idle engine reads these)
# ---------------------------------------------------------------------------

def idle_mint_allowed(conn, place_id):
    """Read-only peek at the idle-letter ledger — the snapshot pass asks
    before offering write_letter as a spontaneous option."""
    day = _now_abs(conn) // 1440
    st = _counters(_load_state(conn), day)
    if len(_active(all_letters(conn))) >= ACTIVE_LETTER_CAP:
        return False
    if st["minted_fort"].get(f"idle|{place_id or '?'}", 0) >= IDLE_PER_FORT_PER_DAY:
        return False
    return st["minted"].get("idle", 0) < IDLE_PER_WORLD_PER_DAY


def souls_with_unanswered_mail(conn, place_id=None):
    """{cid: letter} for every NPC holding a letter they have not answered.
    One letter per soul — the oldest debt first."""
    pid = _player_id(conn)
    try:
        from db import dungeon as _dg_mail
    except Exception:
        _dg_mail = None
    out = {}
    for l in sorted(all_letters(conn), key=lambda x: x.get("sent_minute", 0)):
        if l.get("state") not in ("delivered_hand", "collected")                 or is_plot_mail(l) or is_blackmail_mail(l) or is_betray_mail(l):
            continue
        if l.get("matter_answers") and not (l.get("body") or "").strip():
            continue        # a blank page carrying only the lord's decisions: nobody answers it (bf1104)
        rcid = l["recipient_cid"]
        if rcid == pid or rcid in out:
            continue
        if _dg_mail is not None and _dg_mail.edge_of(conn, rcid):
            continue
        if place_id and place_of_char(conn, rcid) != place_id:
            continue
        out[rcid] = l
    return out


def _remote_replies(conn, today_ord, now):
    """Non-bubble souls answer their mail: a background LLM reply while the
    window is fresh and the slot is free; the understudy past the window.
    Catch-up never stalls and never needs the model."""
    bubble = _bubble_fort()
    pending = souls_with_unanswered_mail(conn)
    if not pending:
        return
    # A Span suspends the idle engine, so the castle's mail lane (a resident
    # walks to her desk and writes) never runs in it: a fortnight's letters
    # from inside the walls went unanswered (report 20261104-002316). Only in a
    # span do the day steps answer the bubble too; on a normal tick the
    # residents are still left to the idle lane, which walks them to a desk.
    from db import needs
    in_span = bool(needs.SPAN_SUSPEND)
    per_day = REMOTE_REPLY_JOBS_PER_SPAN_DAY if in_span else REMOTE_REPLY_JOBS_PER_DAY
    st = _counters(_load_state(conn), today_ord)
    for rcid, letter in sorted(pending.items()):
        due = int(letter.get("reply_due_minute") or 0)
        if due <= 0 or now < due:
            continue
        overdue = now - due
        if overdue >= REMOTE_REPLY_OVERDUE_MIN and no_llm():
            # Anywhere, bubble included: if the idle engine's league never
            # gave them the hour, the understudy answers (probe mode only:
            # NO CANNED VOICE, a live realm's reply waits for the model).
            _understudy_reply(conn, letter, now)
            continue
        place = place_of_char(conn, rcid)
        if place and place == bubble and not in_span:
            continue  # the idle engine answers for the bubble while fresh
        if in_span and place and place == bubble and no_llm():
            # no model: nothing will write it later either; the marker now
            if _understudy_reply(conn, letter, now):
                continue
        if st["remote_replies"] < per_day:
            if _queue_remote_reply(conn, letter, now):
                st["remote_replies"] += 1
                _save_state(conn, st)


REPLY_RETRY_MIN = 60         # a reply the model has not yet written is tried again after this


def _understudy_reply(conn, letter, now):
    """The answer when no model writes one. NO CANNED VOICE (user,
    2026-11-03): only under SOVEREIGN_NO_LLM=1 (the probe mode) does it
    answer, and then with the plain NO_LLM marker, never a period-voice
    line; the silences (a cold regard, a proposal) are decisions, not
    voice, and stay. With the model live (or merely not loaded) the letter
    is left HELD - unanswered, tried again a game hour on - and False is
    returned. True when the letter was dealt with."""
    if not no_llm():
        letter["reply_due_minute"] = now + REPLY_RETRY_MIN
        save_letter(conn, letter)
        return False
    rcid, scid = letter["recipient_cid"], letter["sender_cid"]
    opinion = 0
    try:
        row = _one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                         "(b:Character {id: $b}) RETURN r.value",
                   {"a": rcid, "b": scid})
        opinion = int(row[0]) if row and row[0] is not None else 0
    except Exception:
        pass
    if opinion < -20 and _crc(letter["id"]) % 3 == 0 and not letter.get("visit_id"):
        # (never silence on a VISIT: the decision is already made on delivery and the
        # lord learns it only from this reply - visits epic)
        create_reply(conn, letter, "", no_reply=True)
        return True
    if letter.get("intent") == "proposal":
        # A proposal of marriage is sealed as an INSTRUMENT (db/matches.py),
        # never answered by a canned line (Realm Statecraft 3.1, NO CANNED
        # VOICE): the understudy is silent here.
        create_reply(conn, letter, "", no_reply=True)
        return True
    create_reply(conn, letter, NO_LLM_MARKER)
    return True


def _queue_remote_reply(conn, letter, now):
    """Ride the single ambient slot with a snapshot; the job may not touch
    the DB — its text lands on the next pass via _pending_replies."""
    m = None
    try:
        import mainref
        m = mainref.live_main()
    except Exception:
        pass
    client = model_client()
    if client is None:
        return _understudy_reply(conn, letter, now)
    snapshot = _reply_snapshot(conn, letter)
    import tick_engine

    def job(evs):
        text = _llm_reply(client, snapshot)
        with _REPLY_LOCK:
            _pending_replies.append((letter["id"], text))

    return tick_engine.queue_background(job)


import threading as _threading
_REPLY_LOCK = _threading.Lock()
_pending_replies = []  # [(letter_id, reply_body|None)] — drained by passes


def drain_pending_replies(conn):
    """Land any background reply text (called from both passes)."""
    try:
        from db import instrument_cover   # the lines beneath the seals
        instrument_cover.drain(conn)
    except Exception as exc:
        print(f"[post] covering lines not drained: {exc}")
    with _REPLY_LOCK:
        batch, _pending_replies[:] = list(_pending_replies), []
    now = _now_abs(conn)
    for lid, text in batch:
        letter = load_letter(conn, lid)
        if not letter or letter.get("state") in TERMINAL_STATES:
            continue
        if isinstance(text, dict) and text.get("feelings"):
            apply_letter_feelings(conn, letter.get("recipient_cid"),
                                  letter.get("sender_cid"), text["feelings"], lid,
                                  letter=letter)
        if text is None:
            _understudy_reply(conn, letter, now)
        elif text == "" or (isinstance(text, dict) and text.get("no_reply")):
            create_reply(conn, letter, "", no_reply=True)
        else:
            parts = text if isinstance(text, dict) else {"body": text}
            rid = create_reply(conn, letter,
                               (parts.get("body") or "")[:NPC_BODY_MAX],
                               gist=parts.get("gist") or "",
                               answered_gist=parts.get("answered_gist") or "")
            if rid and (parts.get("greeting") or parts.get("closing")):
                try:
                    from db import letter_form
                    reply = load_letter(conn, rid)
                    if reply is not None:
                        letter_form.apply_parts(reply,
                                                parts.get("greeting") or "",
                                                parts.get("closing") or "")
                        save_letter(conn, reply)
                except Exception as exc:
                    print(f"[post] reply parts skipped: {exc}")


def matter_answer_lines(letter):
    """What the lord DECIDED in a letter carrying matter_answers, one plain line each
    (facts only: the matter's own line, the verb or choice he gave). Data for the
    reply's made_known list, never wording for a character."""
    out = []
    for a in letter.get("matter_answers") or []:
        if not isinstance(a, dict):
            continue
        verb = str(a.get("choice") or a.get("verb") or "").replace("_", " ").strip()
        line = " ".join(str(a.get("line") or "").split())[:200]
        if not verb and not line:
            continue
        # an ORDER the lord sealed (matter_post: order=True) is a command, not a decision
        head = "The writer orders" if a.get("order") else "The writer decided"
        out.append(f"{head}: {verb or 'an answer'}" + (f" - on the matter: {line}" if line else ""))
    return out


# How a reply to a letter that spoke of a VISIT is to be told the decision.
# The orchestrator writes it (a habit described, never a sample line). Empty =
# omitted: the decision then rides as bare fact lines (visits.answer_lines).
VISIT_REPLY_BRIEF = (
    "Their letter spoke of a visit between you, and the lines that follow say how it "
    "stands and what you have already decided. Your answer gives that decision, as you "
    "would give it: gladly, dutifully, reluctantly or coolly, by your nature and your "
    "regard for them. Name no other day and no other length of stay than these lines "
    "hold, and invent no event to explain a refusal; a feeling of your own is enough."
)


def _visit_lines(conn, letter):
    if not (letter.get("visit_id") or letter.get("matter_answers")):
        return []
    try:
        from db import visits
        return visits.answer_lines(conn, letter)
    except Exception as exc:
        print(f"[post] visit lines skipped: {exc}")
        return []


def writer_dossier(conn, writer_cid, reader_cid):
    """main.letter_dossier through the live main: what the writer knows of the reader and
    of themself, the parley prompt's own dossier (user 11-04). "" with no live main (a probe
    without the server) or on failure - the letter is written as before."""
    try:
        import mainref
        m = mainref.live_main()
        fn = getattr(m, "letter_dossier", None) if m else None
        return (fn(conn, writer_cid, reader_cid) or "") if fn else ""
    except Exception as exc:
        print(f"[post] writer dossier skipped: {exc}")
        return ""


def _reply_snapshot(conn, letter):
    """Everything the reply prompt needs, gathered on the request thread."""
    rcid = letter["recipient_cid"]
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN c.name, c.personality_description, c.roles",
               {"id": rcid})
    # The letters already between them, as this soul remembers them (the one
    # being answered is shown apart, below).
    thread = letter_thread_block(conn, rcid, letter["sender_cid"], rcid,
                                 exclude=(letter["id"],))
    return {
        "name": (row[0] if row else "someone"),
        "personality": ((row[1] if row else "") or "")[:300],
        "station": ", ".join((row[2] if row else None) or [])[:80],
        "sender_label": _sender_label(conn, letter, rcid),
        # the WHOLE of what he wrote reaches the one who answers it (the cap
        # is the composer's, BODY_MAX; it was cut at 800 here)
        "body": letter.get("body", "")[:BODY_MAX],
        "intent": letter.get("intent", "news"),
        "thread": thread,
        # What their letter makes known to the answerer (deed_ids), in
        # neutral sentences with the names THEY may use.
        "made_known": made_known_lines(conn, letter, rcid) + matter_answer_lines(letter),
        # a visit under discussion and what was decided on it, as DATA (db/visits.py)
        "visit": _visit_lines(conn, letter),
        # who the answerer is and what they know of the sender - the parley's dossier, the
        # same whatever kind of letter it is (user 11-04)
        "dossier": writer_dossier(conn, rcid, letter.get("sender_cid") or ""),
    }


def _feelings_text():
    from db.letter_form import FEELINGS_FIELD_TEXT
    return FEELINGS_FIELD_TEXT


def apply_letter_feelings(conn, reader_cid, writer_cid, feelings, letter_id="", letter=None):
    """A letter READ moves the reader's feelings toward its writer (user 11-04), up to
    letter_form.LETTER_FEEL_CAP a stat, through dialogue_actions.apply_felt (the one door,
    the day cap included). `feelings`: [(stat, delta)] from letter_form.clean_feelings.

    The outcome is RECORDED on the letter that was read (`felt`: {reader, minute, moves:
    [{stat, asked, moved, why?}]}; a move of 0 records too, `why` = bound | day_cap | turn_cap
    when it fell short), so the Letters window can
    say how it was taken. STALE-SAVE: the record is written on a fresh load, and ALSO onto the
    caller's in-memory copy (`letter`), because create_reply saves that copy straight after
    (set_state) and would otherwise wipe it. -> the moves list ([] when nothing was applied)."""
    if not reader_cid or not writer_cid or reader_cid == writer_cid or not feelings:
        return []
    try:
        import dialogue_actions
        from db.letter_form import LETTER_FEEL_CAP
    except Exception as exc:
        print(f"[letter-feel] skipped: {exc}")
        return []
    moves = []
    for stat, delta in feelings:
        try:
            # bf1107b P5 (user 11-05: "I don't get the asked section?"): the detail door says
            # WHY a move fell short - "bound" (the score already at its height or depth) is
            # not the day's cap, and the Letters window words them apart.
            moved, _new, why = dialogue_actions.apply_felt_detail(
                conn, reader_cid, writer_cid, stat, delta, turn_cap=LETTER_FEEL_CAP)
            print(f"[letter-feel] {str(reader_cid)[:8]}->{str(writer_cid)[:8]} {stat} "
                  f"asked {delta:+d} moved {moved:+d}{f' ({why})' if why else ''} ({letter_id})")
            mv = {"stat": stat, "asked": int(delta), "moved": int(moved)}
            if why and int(moved) != int(delta):
                mv["why"] = why
            moves.append(mv)
        except Exception as exc:
            print(f"[letter-feel] {stat} skipped: {exc}")
    lid = letter_id or (letter or {}).get("id") or ""
    if moves and lid:
        try:
            fresh = load_letter(conn, lid)
            if fresh is not None:
                old = fresh.get("felt") if isinstance(fresh.get("felt"), dict) else None
                if old and old.get("reader") == reader_cid:
                    felt = {**old, "moves": list(old.get("moves") or []) + moves}
                else:
                    felt = {"reader": reader_cid, "minute": _now_abs(conn), "moves": moves}
                fresh["felt"] = felt
                save_letter(conn, fresh)
                if letter is not None:
                    letter["felt"] = felt
        except Exception as exc:
            print(f"[letter-feel] record skipped: {exc}")
    return moves


# How a letter was taken, in words. NARRATION (never a soul's voice): the same phrases the
# parley prints for a heart moving toward the lord (game/src/core/parley.ts FEELING_TEXT, the
# "toward you" forms); `{X}` is the reader as the lord knows them.
_FELT_ORDER = ("opinion", "trust", "esteem", "fear", "attraction")
_FELT_UP = {"opinion": "{X} liked that", "trust": "{X} trusts you a little more",
            "esteem": "{X} thinks better of you", "fear": "{X} grows warier of you",
            "attraction": "{X} is drawn to you"}
_FELT_DOWN = {"opinion": "{X} disliked that", "trust": "{X} trusts you a little less",
              "esteem": "{X} thinks less of you", "fear": "{X} is less afraid of you",
              "attraction": "{X} is put off"}
_FELT_RISE_IS_BAD = ("fear",)


def felt_payload(conn, letter, viewer_cid):
    """{"felt", "felt_line", "felt_tone"} for a letter the viewer WROTE and whose reader's
    feelings were recorded; {} otherwise (never on someone else's letter, never on one that
    was not applied, never a masked soul's real name). `felt` is the debug numbers:
    {reader, minute, moves:[{stat, asked, moved}]}; `felt_tone` good|bad|none."""
    felt = letter.get("felt")
    if not isinstance(felt, dict) or not felt.get("moves"):
        return {}
    if letter.get("sender_cid") != viewer_cid or felt.get("reader") != letter.get("recipient_cid"):
        return {}
    line, tone_word = felt_words(conn, viewer_cid, felt["reader"], felt["moves"])
    return {"felt": felt, "felt_line": line, "felt_tone": tone_word}


def felt_words(conn, viewer_cid, reader_cid, moves):
    """(line, tone) for how `reader_cid` took something of the viewer's - the parley's
    words for a heart that moved, from the moves AS APPLIED ([{stat, moved}]); the name as the
    viewer knows them. Shared by the letter's line and the Span's answered ask (bf1105)."""
    net = {}
    for m in moves or []:
        try:
            net[m["stat"]] = net.get(m["stat"], 0) + int(m["moved"])
        except (KeyError, TypeError, ValueError):
            continue
    try:
        from db import diplomacy
        who = diplomacy.label_of(conn, viewer_cid, reader_cid) or "They"
    except Exception:
        who = "They"
    parts, tone = [], 0
    for stat in _FELT_ORDER:
        d = net.get(stat, 0)
        if not d:
            continue
        text = (_FELT_UP if d > 0 else _FELT_DOWN)[stat]
        parts.append(text.replace("{X} ", "", 1) if parts else text.replace("{X}", who))
        tone += (1 if d > 0 else -1) * (-1 if stat in _FELT_RISE_IS_BAD else 1)
    if not parts:
        line, tone_word = f"It left no mark on {who}.", "none"
    else:
        line = (parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", and " + parts[-1]) + "."
        tone_word = "good" if tone > 0 else "bad" if tone < 0 else "none"
    return line, tone_word


def _gist_text():
    from db.letter_form import GIST_FIELD_TEXT
    return GIST_FIELD_TEXT


def _answered_gist_text():
    from db.letter_form import ANSWERED_GIST_FIELD_TEXT
    return ANSWERED_GIST_FIELD_TEXT


def _letter_parts_rule():
    from db.letter_form import LETTER_PARTS_RULE
    return LETTER_PARTS_RULE


# An NPC answers a letter, system message. Slots: {name}, {station}, {sender_label},
# {personality}, {dossier_note} (POST_REPLY_DOSSIER_NOTE + a space when the
# message opens with a dossier, else empty), {letter_parts_rule}, {gist_field_text},
# {answered_gist_field_text}, {feelings_text} (all from db.letter_form / _feelings_text).
POST_REPLY_SYS = (
    "You are {name}, {station} "
    "in the year 1066. A letter has come to your hand and this hour you "
    "sit to answer it. You know the sender as: {sender_label}. "
    "Your nature: {personality}. "
    "{dossier_note}{letter_parts_rule} "
    'Reply STRICT JSON: {"no_reply": <true if you choose silence>, '
    '"greeting": "<the opening line of your answer>", '
    '"body": "<the letter you write, as long as you would make it - a few lines or a full page of up to 400 words, by your nature, your bond to the reader and what there is to say; period voice, '
    'first person>", "closing": "<your last words before your name>", '
    '"gist": "<{gist_field_text}>", '
    '"answered_gist": "<{answered_gist_field_text}>", '
    '"feelings": [<{feelings_text}>]}')

# The sentence POST_REPLY_SYS gains when the reply message opens with the
# dossier of what the writer knows of the sender. No slots.
POST_REPLY_DOSSIER_NOTE = (
    "The message opens with what you know of yourself and of the one who "
    "wrote: your bond to them, your past together, your exact feelings toward "
    "them. Answer as that person, to that person.")


def _llm_reply(client, snap):
    """One short completion; None = failed (understudy takes it)."""
    from prompt_fill import fill
    system = fill(
        POST_REPLY_SYS,
        name=snap['name'], station=snap['station'] or 'a soul of the realm',
        sender_label=snap['sender_label'], personality=snap['personality'],
        dossier_note=(POST_REPLY_DOSSIER_NOTE + " " if snap.get("dossier") else ""),
        letter_parts_rule=_letter_parts_rule(), gist_field_text=_gist_text(),
        answered_gist_field_text=_answered_gist_text(),
        feelings_text=_feelings_text())
    user = ((snap["dossier"] + "\n\n") if snap.get("dossier") else "")
    user += ((snap["thread"] + "\n\n") if snap.get("thread") else "")
    # no "(its intent seems: ...)": the lord's letters carry no intent label now
    # (bf1104d, user) - the reader takes a letter by its words
    user += f"Their letter reads: \"{snap['body']}\""
    if snap.get("made_known"):
        user += (f" Their letter also makes known to you: "
                 f"{'; '.join(snap['made_known'])}.")
    if snap.get("visit"):
        user += " " + (VISIT_REPLY_BRIEF + " " if VISIT_REPLY_BRIEF else "") \
            + " ".join(snap["visit"])
    try:
        resp = client.chat.completions.create(
            model="default", max_tokens=1300, temperature=0.8, timeout=90.0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            # A JSON lane fails SAFE if the model reasons (the parse rejects a
            # thinking trace and the letter simply goes unanswered), but it
            # fails slowly and for nothing. Zero it like every other lane.
            extra_body={"thinking_budget_tokens": 0})
        raw = (resp.choices[0].message.content or "").strip()
        # AGENTS.md LLM law 4: extract the block, not a find/rfind slice.
        from llm_util import extract_json_block
        data = json.loads(extract_json_block(raw or "{}") or "{}")
        from db import letter_form as _lf
        felt = _lf.clean_feelings(data.get("feelings"))
        if data.get("no_reply"):
            # silence still felt something (user 11-04): the feelings ride the silence
            return {"no_reply": True, "feelings": felt} if felt else ""
        # The answer's three parts (db/letter_form.py; a copied transcript
        # stamp or day header is cut off the body there).
        from db import letter_form
        g, body, c = letter_form.clean_parts(
            {"greeting": data.get("greeting"),
             "body": data.get("body") or data.get("reply_body"),
             "closing": data.get("closing")}, snap["name"])
        if not body:
            return None
        return {"greeting": g, "body": body, "closing": c,
                "gist": letter_form.clean_gist(data.get("gist")),
                "answered_gist": letter_form.clean_gist(
                    data.get("answered_gist")),
                "feelings": felt}
    except Exception as exc:
        print(f"[post] llm reply failed: {exc}")
        return None
