"""
carriers.py - THE ONE PIPELINE every Epic C6 sender uses (spy reports, envoy
reports, kin abroad, informers): a report is HELD by a bearer, it travels, it
is DELIVERED, and only then is it KNOWN.

THE LAW (the user's, "nothing simply arrives"; war-ambition section 9):

  * A report a soul abroad has made is not the lord's knowledge. It is a
    CarrierItem riding the road for exactly the days a courier would take
    (diplomacy.courier_days), and nothing is written onto the viewer -
    realm_knowledge, KNOWS_DEED - until it has reached him.
  * It reaches the PLAYER only as WORD, through the ONE door (db/word.py):
      - at home, his councillor / kin HOLDS it and tells it when he is
        asked (the 'Hear his news' chip: word.pending_for_bearer /
        word.deliver_for_bearer, household scope) - ruling c6b.2 (A);
      - away from his seat, or when the bearer cannot be in the keep, it is
        forwarded as a LETTER (word.send_word scope 'far'), written by the
        model on the existing letter-drafting path; with no model the letter
        WAITS - there is no canned body, ever;
      - a source who writes the lord directly (kin abroad, an envoy's own
        letter) is a far letter from the first day.
    The word's delivery (spoken, or the letter opened) is the commit: this
    module learns of it through sync_delivered / on_word_delivered /
    on_letter_read and writes realm_knowledge and KNOWS_DEED THEN.
  * An NPC ruler's reports go by the same pipeline (parity); the NPC viewer
    needs no letter - it commits on the arrival day, keyed, so a month jumped
    equals a month played.
  * A letter that is read by a snooper teaches the SNOOPER what it carries
    (its deed ids), never the lord's realm_knowledge.

THE STORE. GameState.diplomacy_state["carriers"] = {carrier_id: item} and
["carrier_seq"], written only through diplomacy.edit (its one writer). No new
table or column. The held-at-home news is the word event (word's own store):
this module keeps NO second pending store; `tidings_for` reads it.

ITEM (all ids and ints; facts are plain sentences for the model, never shown):
  {"id", "kind", "source_kind" ('envoy'|'kin_abroad'|'informer'|'agent'|
   'spymaster'), "source_cid", "viewer_cid", "viewer_top", "recipient_cid",
   "from_fort", "to_fort", "subject_top", "sent_day", "arrive_day",
   "state" ('riding'|'letter'|'staged'|'committed'|'void'), "word_id",
   "false_report", "read_by" [cid], "payload": {...}}

PAYLOAD (every key optional):
  "known"     True: commit record_known on subject_top (until_day = day +
              known_days, default diplomacy.ENVOY_KNOWN_DAYS)
  "figures"   {...} record_report(subject_top, seen_day, figures)
  "trade"     {...} record_trade(subject_top, seen_day, known_days, picture)
  "intent"    {"level", "attacker_top" (default subject_top), "target_top",
               "stage", "cause", "signs"} -> record_intent; or
              {"none": True, "attacker_top"} -> clear_intent (a sweep that found
              no ambition)
  "secrets"   [{"about_cid", "kind", "deed_id"}] -> record_secret (+ taught)
  "deed_ids"  [Deed.id] taught to the reader (via 'letter' or 'told')
  "facts"     [plain sentence, ...] for the bearer's turn / the letter
  "task_result" {"await_continue": bool, ...} (a task awaiting his leave)
  "sender_relation" optional override: 'spymaster'|'envoy'|'kin'|'informer'|
              'agent' for the letter frame
"""
from __future__ import annotations

import json

KINDS = ("envoy_report", "envoy_task", "kin_report", "kin_task",
         "spy_report", "informer_report", "road_rumour")
SOURCE_KINDS = ("envoy", "kin_abroad", "informer", "agent", "spymaster", "road")
KNOWN_DAYS_DEFAULT = 45          # diplomacy.ENVOY_KNOWN_DAYS, if it is missing
WRITE_HOUR_MIN = 540             # a report is handed over / written at nine
FORWARD_GRACE_DAYS = 0           # away from his seat: forwarded the day he is found away

# The framing added to the letter-drafting prompt (c6_opus_text.md slot 1). Paste
# exactly; the slots are filled by letter_frame().
CARRIER_LETTER_FRAME = (
    "You write as {sender_shown}, {relation_words}, from {place_shown}, to the lord. "
    "Set down every fact below plainly,\nin your own manner - as your station and "
    "your bond to him would have you write - and add no deed, name or figure\n"
    "that is not among them.{continue_line}")
_RELATION_WORDS = {
    "spymaster": "his spymaster",
    "envoy": "his envoy at that court",
    "kin": "of his own blood, living in that house",
    "informer": "one who sends him word in secret",
    "agent": "his man in that place",
    "marshal": "his marshal",
    "steward": "his steward",
    "road": "who keeps watch on the roads",
    # Opus text 11-01: one who forwards a report that is not his own (a steward, the household)
    "forwarder": "who keeps his house and writes on what was brought to him",
}
_CONTINUE_LINE = (" At the close, ask his leave whether to press on\nwith what he "
                  "set you to.")
_SOURCE_RELATION = {"envoy": "envoy", "kin_abroad": "kin", "informer": "informer",
                    "agent": "agent", "spymaster": "spymaster", "road": "road"}


# --------------------------------------------------------------- tiny helpers

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _today(conn):
    from db import realm_knowledge as rk
    return rk.today_ord(conn)


def _player(conn):
    from db import realm_knowledge as rk
    return rk.player_id(conn)


def _alive(conn, cid):
    if not cid:
        return False
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(row) and not bool(row[0])


def _top_title(conn, cid):
    """The highest title cid holds, or ''."""
    from db import death_engine as de
    best = ("", -1)
    for tid, tier in sorted(_rows(
            conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN t.id, t.tier", {"c": cid})):
        rank = de.TIER_ORDER.get(tier or "", 0)
        if rank > best[1]:
            best = (tid, rank)
    return best[0]


def _holder_of(conn, tid):
    """The living holder of title tid, or ''."""
    from db import death_engine as de
    row = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                     f"WHERE {de.alive('c')} RETURN c.id ORDER BY c.id", {"t": tid})
    return row[0] if row else ""


def _road_days(conn, from_fort, to_fort):
    if from_fort and from_fort == to_fort:
        return 0
    from db import diplomacy
    return max(1, int(diplomacy.courier_days(conn, from_fort, to_fort) or 1))


def _known_days():
    try:
        from db import diplomacy
        return int(diplomacy.ENVOY_KNOWN_DAYS)
    except Exception:
        return KNOWN_DAYS_DEFAULT


def _state_edit(conn, st, fn):
    """Run fn(carriers_dict, st) against the diplomacy state: through
    diplomacy.edit (one statement) - or in memory on `st` when a caller that
    already holds the state (diplomacy.daily_step, which saves it at its end
    and would otherwise overwrite this write) passes it in."""
    def _go(s):
        s.setdefault("carriers", {})
        s.setdefault("carrier_seq", 0)
        return fn(s["carriers"], s)
    if st is not None:
        return _go(st)
    from db import diplomacy
    return diplomacy.edit(conn, _go)


def _load_items(conn, st=None):
    if st is None:
        from db import diplomacy
        st = diplomacy.load_state(conn)
    items = st.get("carriers")
    return items if isinstance(items, dict) else {}


def get(conn, carrier_id, st=None):
    """A copy of one item, or None."""
    it = _load_items(conn, st).get(carrier_id)
    return json.loads(json.dumps(it)) if isinstance(it, dict) else None


def items(conn, viewer_cid=None, state=None, st=None):
    """Copies of the items (oldest id first), optionally of one viewer / state."""
    raw = _load_items(conn, st)
    out = []
    for k in sorted(raw):
        it = raw[k]
        if viewer_cid and it.get("viewer_cid") != viewer_cid:
            continue
        if state and it.get("state") != state:
            continue
        out.append(json.loads(json.dumps(it)))
    return out


_WORD_INDEX = [None, {}]   # [diplomacy_state_raw, {word_id: [(carrier_id, state), ...]}]


def _word_index(conn):
    from db import diplomacy
    raw = diplomacy._read_state_raw(conn)
    if raw == _WORD_INDEX[0]:
        return _WORD_INDEX[1]
    idx = {}
    if raw and '"carriers"' in raw:
        try:
            cars = (json.loads(raw) or {}).get("carriers")
        except Exception:
            cars = None
        if isinstance(cars, dict):
            for k in sorted(cars):
                it = cars[k]
                wid = it.get("word_id") if isinstance(it, dict) else ""
                if wid:
                    idx.setdefault(wid, []).append((k, it.get("state") or ""))
    _WORD_INDEX[0] = raw
    _WORD_INDEX[1] = idx
    return idx


# ------------------------------------------------------------------- dispatch

def dispatch_report(conn, *, kind, source_kind, source_cid, viewer_cid,
                    recipient_cid, from_fort, to_fort, sent_day, payload,
                    subject_top="", false_report=False, st=None):
    """A soul abroad (`source_cid`, at `from_fort`) has made a report for
    `viewer_cid`'s knowledge; `recipient_cid` is who it is addressed to at
    `to_fort` (the viewer himself, or the councillor / kin who keeps it for
    him). Returns the item (with "arrive_day"). The report rides
    `diplomacy.courier_days` (0 days only inside one fort) and is NOT known to
    the viewer until it is delivered (see the module header).

    A player's direct letter (recipient is the lord, the road is more than a
    day) is sealed into word at once - the post is then the one road. Pass
    `st` when called from inside diplomacy.daily_step (see _state_edit).
    Never raises on a bad call: returns {"ok": False, "reason"}."""
    if not (viewer_cid and source_cid and isinstance(payload, dict)):
        return {"ok": False, "reason": "no viewer, source or payload"}
    if kind not in KINDS:
        return {"ok": False, "reason": f"unknown kind {kind}"}
    sent_day = int(sent_day)
    road = _road_days(conn, from_fort, to_fort)
    vtop = _top_title(conn, viewer_cid)
    pl = json.loads(json.dumps(payload))
    pl["facts"] = [str(f).strip() for f in (pl.get("facts") or []) if str(f or "").strip()]

    def _add(cars, s):
        s["carrier_seq"] = int(s.get("carrier_seq") or 0) + 1
        cid_ = f"car_{s['carrier_seq']:05d}"
        it = {"id": cid_, "kind": kind, "source_kind": source_kind,
              "source_cid": source_cid, "viewer_cid": viewer_cid,
              "viewer_top": vtop, "recipient_cid": recipient_cid or viewer_cid,
              "from_fort": from_fort or "", "to_fort": to_fort or "",
              "subject_top": subject_top or "", "sent_day": sent_day,
              "arrive_day": sent_day + road, "state": "riding", "word_id": "",
              "false_report": bool(false_report), "read_by": [], "payload": pl}
        cars[cid_] = it
        return json.loads(json.dumps(it))
    item = _state_edit(conn, st, _add)
    pid = _player(conn)
    if viewer_cid == pid and item["recipient_cid"] == pid and road > 0 and _can_bear(conn, source_cid):
        _mint(conn, item, "far", sender=source_cid, origin=from_fort, st=st)
        item = get(conn, item["id"], st) or item
    elif road == 0 and st is None:
        daily_step(conn, sent_day)
        item = get(conn, item["id"]) or item
    return item


# ---------------------------------------------------------------- the letter

def _place_name(conn, place):
    row = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": place}) if place else None
    return (row[0] if row and row[0] else "") or "their own hall"


def letter_frame(conn, item, sender_cid):
    """CARRIER_LETTER_FRAME filled for `sender_cid` writing this item (the
    sender is the source, or the councillor / kin who forwards it)."""
    from db import word
    rel = (item.get("payload") or {}).get("sender_relation") or ""
    if not rel:
        rel = _SOURCE_RELATION.get(item.get("source_kind"), "agent")
        if sender_cid != item.get("source_cid") and rel in ("informer", "agent"):
            # forwarded: 'his spymaster' only if the writer holds that seat; a steward is not one
            spy = ""
            try:
                from db import officer_missions
                lord = item.get("viewer_cid") or ""
                spy = officer_missions.seat_holder(conn, lord, "spymaster") if lord else ""
            except Exception:
                spy = ""
            rel = "spymaster" if (spy and spy == sender_cid) else "forwarder"
    try:
        from db import post_engine
        place = post_engine.place_of_char(conn, sender_cid)
    except Exception:
        place = ""
    cont = bool(((item.get("payload") or {}).get("task_result") or {}).get("await_continue"))
    return CARRIER_LETTER_FRAME.format(
        sender_shown=word.tok(sender_cid),
        relation_words=_RELATION_WORDS.get(rel, _RELATION_WORDS["agent"]),
        place_shown=_place_name(conn, place), continue_line=_CONTINUE_LINE if cont else "")


def _facts_for(conn, item, sender_cid=None):
    """The plain facts a report carries (the letter frame is a separate field of
    word's letter payload - letter_frame - never one of the facts)."""
    return list((item["payload"] or {}).get("facts") or [])


def _set_item(conn, carrier_id, st=None, **upd):
    def _go(cars, _s):
        it = cars.get(carrier_id)
        if isinstance(it, dict):
            it.update(upd)
    _state_edit(conn, st, _go)


def _mint(conn, item, scope, *, sender, origin, st=None, anchor="sent"):
    """Hand the report to word - the ONE door. 'far' = a letter by `sender`
    from `origin`, model-written (waits for the model); 'household' = held by
    `sender` (the bearer) for the lord to ask. Records the word event on the
    item. Returns the event id or None."""
    from db import word
    pid = _player(conn)
    if not pid:
        return None
    # a report minted when it ARRIVES (anchor 'arrive') is dated by its arrival, never by its dispatch:
    # a long road must not make a fresh letter look a month old to word's lookback
    day = int(item["arrive_day"] if (scope == "household" or anchor == "arrive") else item["sent_day"])
    at = day * 1440 + WRITE_HOUR_MIN
    # a prisoner or a dead man is no tie to write by (word.far_sender seeks one among the subjects)
    subj = [c for c in (item["source_cid"], item["recipient_cid"]) if c and c != pid and _can_bear(conn, c)]
    ev_id = word.send_word(
        conn, facts=_facts_for(conn, item), subjects=subj, origin_id=origin, scope=scope,
        kind="carrier_report", bearer=sender if scope == "household" else None,
        sender=sender if scope == "far" else None, at_minute=at,
        ask_only=(scope == "household"),
        frame=letter_frame(conn, item, sender) if (scope == "far" and sender) else "")
    if ev_id:
        _set_item(conn, item["id"], st, word_id=ev_id,
                  state="staged" if scope == "household" else "letter",
                  holder=(sender or "") if scope == "household" else "")
    else:
        # nobody could write (no tie, no facts): the report is void, never invented
        _set_item(conn, item["id"], st, state="void")
    return ev_id


# --------------------------------------------------------------------- commit

def commit_carrier(conn, carrier_id, reader_cid, *, how="letter", day_ord=None, st=None):
    """`reader_cid` has READ / HEARD this report. Idempotent per (item, reader).
    Always teaches the reader the deeds it carries (a snooper who opens a
    stolen letter learns them - realm_knowledge is not his); when the reader
    is the item's viewer it also commits realm_knowledge and marks the item
    'committed'. `how`: 'letter' | 'told' (the bearer spoke it) | 'in_person'.
    Returns {"ok", "taught": [deed ids], "committed": bool, "already": bool}."""
    it = get(conn, carrier_id, st)
    out = {"ok": False, "taught": [], "committed": False, "already": False}
    if not it or not reader_cid:
        return out
    day = int(day_ord if day_ord is not None else _today(conn))
    if reader_cid in (it.get("read_by") or []):
        out.update(ok=True, already=True)       # committed=False: THIS call commits nothing
        return out
    out["ok"] = True
    pl = it["payload"] or {}
    via = "letter" if how == "letter" else "told"
    dids = [str(d) for d in (pl.get("deed_ids") or []) if d]
    dids += [str(s.get("deed_id")) for s in (pl.get("secrets") or [])
             if isinstance(s, dict) and s.get("deed_id")]
    from db import deeds
    for did in dict.fromkeys(dids):
        try:
            # NO source: a plot deed learnt with a source would brand its
            # carrier an informer (deeds._maybe_record_lord_informed).
            if deeds.learn(conn, reader_cid, did, via, day * 1440 + 600, queue=False):
                out["taught"].append(did)
        except Exception as exc:
            print(f"[carriers] {reader_cid} did not learn {did}: {exc}")
    viewer = it["viewer_cid"]
    if not _alive(conn, viewer):
        viewer = _successor(conn, it)
    if reader_cid == viewer and it["state"] != "committed":
        _commit_knowledge(conn, it, viewer, how, day)
        out["committed"] = True
    def _go(cars, _s):
        cur = cars.get(carrier_id)
        if isinstance(cur, dict):
            cur.setdefault("read_by", []).append(reader_cid)
            if out["committed"]:
                cur["state"] = "committed"
    _state_edit(conn, st, _go)
    return out


def _successor(conn, it):
    """The viewer's heir on the top title his reports were for, or ''."""
    return _holder_of(conn, it.get("viewer_top") or "") if it.get("viewer_top") else ""


def _commit_knowledge(conn, it, viewer, how, day):
    from db import realm_knowledge as rk
    pl = it["payload"] or {}
    sub = it.get("subject_top") or ""
    seen = int(it["sent_day"])
    prov = {"source_kind": it["source_kind"], "source_cid": it["source_cid"],
            "carrier": how if how in ("letter", "in_person") else "in_person",
            "who_reached": it["recipient_cid"], "seen_day": seen, "reached_day": day}
    if sub and pl.get("known"):
        rk.record_known(conn, viewer, sub, day + int(pl.get("known_days") or _known_days()), prov=prov)
    if sub and isinstance(pl.get("figures"), dict) and pl["figures"]:
        rk.record_report(conn, viewer, sub, seen, pl["figures"], prov=prov)
    if sub and isinstance(pl.get("trade"), dict) and pl["trade"]:
        rk.record_trade(conn, viewer, sub, seen, day + int(pl.get("known_days") or _known_days()), pl["trade"])
    for s in pl.get("secrets") or []:
        if isinstance(s, dict) and s.get("deed_id") and sub:
            if s.get("about_cid"):
                try:                        # he is told WHOSE secret it is (the old _spy_secret did)
                    from db import name_knowledge
                    name_knowledge.ensure_knows_name(conn, viewer, s["about_cid"], "report",
                                                     int(day) * 1440 + WRITE_HOUR_MIN)
                except Exception as exc:
                    print(f"[carriers] name not learnt: {exc}")
            rk.record_secret(conn, viewer, sub, seen, s.get("about_cid") or "",
                             s.get("kind") or "", s["deed_id"])
    # a letter the agent copied (spy_staff.mint_intercept): the report has REACHED the lord, so
    # the copy is his now - in his hand once the model has written it (the player's own
    # agents only; an NPC ruler's report has no reader)
    ic = pl.get("intercept")
    if isinstance(ic, dict) and ic.get("letter_id") and viewer == _player(conn):
        try:
            from db import spy_staff
            spy_staff.release_intercept(conn, ic["letter_id"], viewer)
        except Exception as exc:
            print(f"[carriers] copied letter not handed over: {exc}")
    st_site = pl.get("site")      # D11: a spy's find is the master's only now the report has REACHED him
    if isinstance(st_site, dict) and st_site.get("id") and viewer and not it.get("false_report"):
        try:
            from db import finance_engine as fe, sites
            fst = fe._load_state(conn)
            if sites.learn(fst, viewer, st_site["id"], how="spy", day=int(day)):
                fe._save_state(conn, fst)
        except Exception as exc:
            print(f"[carriers] spy site not learnt: {exc}")
    ent = pl.get("intent")
    if isinstance(ent, dict):
        att = ent.get("attacker_top") or sub
        if ent.get("none"):
            rk.clear_intent(conn, viewer, att, seen_day=seen)
        elif att and ent.get("level") in rk.INTENT_LEVELS:
            rk.record_intent(conn, viewer, att, ent["level"], reached_day=day, seen_day=seen,
                             target_top=ent.get("target_top") or "", stage=ent.get("stage") or "",
                             cause=ent.get("cause") or "", signs=ent.get("signs") or (),
                             source=_INTENT_SOURCE.get(it["source_kind"], "agent"),
                             carrier_cid=it["source_cid"], prov=None)


_INTENT_SOURCE = {"envoy": "envoy", "kin_abroad": "kin", "informer": "informer",
                  "agent": "agent", "spymaster": "agent", "road": "road"}


def on_letter_read(conn, letter, reader_cid, now_min=None):
    """A letter was opened by `reader_cid` (the lord, or a snooper in the post
    nook): commit every carrier item that letter carries. `letter` is the
    post_engine letter dict (or its id). Returns the commit results."""
    if isinstance(letter, str):
        try:
            from db import post_engine
            letter = post_engine.load_letter(conn, letter)
        except Exception:
            letter = None
    ev_ids = set((letter or {}).get("word_events") or [])
    if not ev_ids:
        return []
    idx = _word_index(conn)
    if not idx:
        return []
    matches = sorted({cid_ for wid in ev_ids for cid_, st_ in idx.get(wid, ())
                      if st_ in ("letter", "staged", "committed")})
    if not matches:
        return []
    day = (int(now_min) // 1440) if now_min is not None else _today(conn)
    return [commit_carrier(conn, cid_, reader_cid, how="letter", day_ord=day)
            for cid_ in matches]


def on_word_delivered(conn, ev_ids, reader_cid=None, how="told", now_min=None):
    """The word events `ev_ids` were SPOKEN to the lord (word.deliver_for_bearer
    returns them): commit now rather than at the next daily_step."""
    ev = set(ev_ids or [])
    if not ev:
        return []
    idx = _word_index(conn)
    if not idx:
        return []
    matches = sorted({cid_ for wid in ev for cid_, st_ in idx.get(wid, ())
                      if st_ in ("letter", "staged")})
    if not matches:
        return []
    pid = reader_cid or _player(conn)
    day = (int(now_min) // 1440) if now_min is not None else _today(conn)
    return [commit_carrier(conn, cid_, pid, how=how, day_ord=day)
            for cid_ in matches]


# ----------------------------------------------------------------- daily step

def _lord_at_home(conn, pid):
    from db import word
    seat = word.seat_of(conn, pid)
    here = word.lord_place(conn, pid)
    return bool(seat) and here == seat and not word._lord_travelling(conn, pid), seat


def _can_bear(conn, cid):
    """Alive and not in the cells: a prisoner or a dead man brings no word."""
    if not cid or not _alive(conn, cid):
        return False
    try:
        from db import dungeon
        return not dungeon.edge_of(conn, cid)
    except Exception:
        return True


def _arrive_player(conn, it, day, st=None):
    """A report for the player has reached `to_fort`. At home it is HELD by
    its recipient for him to ask; otherwise it goes on as the recipient's (or
    the source's) letter."""
    from db import word
    pid = _player(conn)
    rec = it["recipient_cid"]
    at_home, seat = _lord_at_home(conn, pid)
    if rec == pid:
        src = it["source_cid"]
        # the source speaks to him face to face (same fort) or has already written
        src_here = False
        if at_home and _can_bear(conn, src):
            try:
                from db import post_engine
                src_here = post_engine.place_of_char(conn, src) == seat
            except Exception:
                src_here = False
        if src_here:
            _mint(conn, it, "household", sender=src, origin=seat, st=st, anchor="arrive")
        elif _can_bear(conn, src):
            _mint(conn, it, "far", sender=src, origin=it["from_fort"], st=st, anchor="arrive")
        else:
            # a caught or dead source never brings his own notice: the steward holds it at
            # home, else a letter by whoever has a tie to the lord (word.far_sender)
            stw = word.steward_of(conn, seat) if (at_home and seat) else None
            if stw and stw != pid and _can_bear(conn, stw):
                _mint(conn, it, "household", sender=stw, origin=seat, st=st, anchor="arrive")
            else:
                _mint(conn, it, "far", sender=None, origin=it["from_fort"], st=st, anchor="arrive")
        return
    try:
        from db import post_engine
        rec_place = post_engine.place_of_char(conn, rec) if _can_bear(conn, rec) else None
    except Exception:
        rec_place = None
    if at_home and rec_place and rec_place == seat:
        _mint(conn, it, "household", sender=rec, origin=seat, st=st, anchor="arrive")
    elif _can_bear(conn, rec):
        _mint(conn, it, "far", sender=rec, origin=rec_place or it["to_fort"], st=st, anchor="arrive")
    elif _can_bear(conn, it["source_cid"]):
        _mint(conn, it, "far", sender=it["source_cid"], origin=it["from_fort"], st=st, anchor="arrive")
    else:
        _mint(conn, it, "far", sender=None, origin=it["from_fort"], st=st, anchor="arrive")


def sync_delivered(conn, day_ord, st=None):
    """Learn from word what has been delivered: a spoken or read word event
    commits its item. A held report whose lord is now away from his seat is
    forwarded as a letter by its keeper (ruling c6b.2 A). A lapsed word voids
    its item. Returns {"committed", "forwarded", "void"}."""
    from db import word
    out = {"committed": 0, "forwarded": 0, "void": 0}
    pid = _player(conn)
    for it in items(conn, st=st):
        if it["state"] not in ("letter", "staged") or not it.get("word_id"):
            continue
        det = word._load(conn, it["word_id"])
        w = (det or {}).get("word") if det else None
        if not isinstance(w, dict):
            continue
        state = w.get("state")
        if state == "delivered":
            if commit_carrier(conn, it["id"], pid,
                              how="letter" if w.get("by") == "letter" else "told",
                              day_ord=day_ord, st=st).get("committed"):
                out["committed"] += 1
        elif state in ("lapsed", "untold"):
            _set_item(conn, it["id"], st, state="void")
            out["void"] += 1
        elif it["state"] == "staged" and w.get("scope") != word.FAR and state in ("pending", "carrying"):
            at_home, _seat = _lord_at_home(conn, pid)
            if not at_home and state == "pending":
                # who holds it: the named bearer, else the recipient, else the source - never the lord
                # himself (a letter he "sent" himself is never read), never a prisoner or a dead man
                keeper = next((c for c in (w.get("bearer"), it.get("holder"), it["recipient_cid"],
                                           it["source_cid"])
                               if c and c != pid and _can_bear(conn, c)), None)
                # the forward is written today: dated now, so a report held a month is not already lapsed
                det["news_at"] = int(day_ord) * 1440 + WRITE_HOUR_MIN
                det["word"]["facts"] = _facts_for(conn, it)
                det["word"]["frame"] = letter_frame(conn, it, keeper) if keeper else ""
                det["word"]["ask_only"] = False
                word._save(conn, it["word_id"], det)
                word._set_state(conn, it["word_id"], "pending", scope=word.FAR,
                                sender=keeper, by_letter=True)
                _set_item(conn, it["id"], st, state="letter")
                out["forwarded"] += 1
    return out


def daily_step(conn, day_ord, st=None):
    """Land every item whose arrive_day has come, in id order (so a jump of N
    days equals N single days). NPC viewer: commit at once (parity, keyed).
    Player: hand it to word (held at home / forwarded by letter). Then
    sync_delivered. Returns {"arrived", "committed", "void", "forwarded"}."""
    day_ord = int(day_ord)
    out = {"arrived": 0, "committed": 0, "void": 0, "forwarded": 0}
    pid = _player(conn)
    for it in items(conn, state="riding", st=st):
        if int(it["arrive_day"]) > day_ord:
            continue
        out["arrived"] += 1
        viewer = it["viewer_cid"]
        if not _alive(conn, viewer):
            viewer = _successor(conn, it)
            if not viewer:
                _set_item(conn, it["id"], st, state="void")
                out["void"] += 1
                continue
        if viewer != pid:
            # a dead viewer's heir (his top title's holder) reads what the courier brought
            r = commit_carrier(conn, it["id"], viewer, how="letter",
                               day_ord=int(it["arrive_day"]), st=st)
            out["committed"] += 1 if r.get("committed") else 0
        else:
            if it["viewer_cid"] != pid:
                _set_item(conn, it["id"], st, viewer_cid=pid)
                it["viewer_cid"] = pid
            _arrive_player(conn, it, day_ord, st=st)
    s = sync_delivered(conn, day_ord, st=st)
    for k in ("committed", "void", "forwarded"):
        out[k] += s[k]
    return out


# -------------------------------------------------------------- what is held

def tidings_for(conn, viewer_cid=None):
    """Who holds a report for the lord that he has not yet asked to hear - the
    tidings badge: {holder_cid: {"count", "kinds": [kind], "source_kinds":
    [..], "subjects": [top title ids], "oldest_day"}}. Reads the held items
    (state 'staged'); the lord hears them through 'Hear his news'."""
    pid = viewer_cid or _player(conn)
    out = {}
    for it in items(conn, viewer_cid=pid, state="staged"):
        h = it.get("holder") or (it["recipient_cid"] if it["recipient_cid"] != pid else it["source_cid"])
        e = out.setdefault(h, {"count": 0, "kinds": [], "source_kinds": [],
                               "subjects": [], "oldest_day": it["arrive_day"]})
        e["count"] += 1
        e["kinds"].append(it["kind"])
        e["source_kinds"].append(it["source_kind"])
        if it["subject_top"]:
            e["subjects"].append(it["subject_top"])
        e["oldest_day"] = min(e["oldest_day"], it["arrive_day"])
    return out


def held_by(conn, cid, viewer_cid=None):
    """The staged items `cid` holds for the lord (copies, oldest first)."""
    pid = viewer_cid or _player(conn)
    return [it for it in items(conn, viewer_cid=pid, state="staged")
            if (cid == it["holder"] if it.get("holder") else cid in (it["recipient_cid"], it["source_cid"]))]


def provenance_line(conn, viewer_cid, attacker_top, day=None):
    """The source / carrier / seen / reached of a standing intent entry, for the
    Rulers window: {"source", "carrier_cid", "seen_day", "reached_day"} or None."""
    from db import realm_knowledge as rk
    e = rk.intent_of(conn, viewer_cid, attacker_top, day)
    if not e:
        return None
    return {"source": e["source"], "carrier_cid": e["carrier_cid"],
            "seen_day": e["seen_day"], "reached_day": e["reached_day"]}

