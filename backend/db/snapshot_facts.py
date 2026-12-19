"""The data half of the idle decide prompt's user message (idle v2, section C).

`idle_engine._snapshot_context` gathers a soul's world on the main thread (it
holds the database); `_decide_llm` voices it on a slot with NO database
access. Everything section C of plans/idle_prompt_v2.md needs that the
snapshot did not carry is gathered HERE, as plain data: no prose, no
rendering, no prompt text. A renderer reads these keys later and chooses what
to say; this module only has to be true.

WHAT LIVES HERE
  * pure helpers - number words, an age as a soul would judge it, the next
    meal, the end of a shift, rank against rank, the faith's sins and virtues
    as lists, the trait-play lines, the scheme and
    the courtship in data, the memories split recent / older;
  * the BATCHED readers behind the person lines - one query per relation for
    the whole room and the whole keep, never one per person (the snapshot runs
    for every soul, many times a game day);
  * `people_lines` / `away_far_lines` - one dict per person.

WHAT A SOUL MAY KNOW (the laws the person lines keep)
  * Her OWN feelings toward someone are exact, from the edges she holds; the
    other's regard of her is an approximate band (feel_words.perceived_range,
    the dialogue's method), never the number.
  * No edge = no history = 0 (the dialogue's rule, thin-souls memory): the
    stored scores are read, never the trait baseline.
  * A stranger is a described figure. Her line carries NO name, no station, no
    tie and no history - only what eyes give (age, sex, what she is doing).
  * Kin she knows to the year; a face she half-knows she judges ("about
    thirty"). A married soul's spouse is told only when the soul knows her.

Failures are loud in the log and soft in the data: a reader that throws leaves
its keys None / empty, never a half-built line.
"""
import json
import re
from datetime import timedelta

from db import feel_words
from db import drama_engine as de
from db import send_out
from db import recall as _recall

# ---------------------------------------------------------------------------
# Words and ages
# ---------------------------------------------------------------------------

_ONES = ("zero", "one", "two", "three", "four", "five", "six", "seven",
         "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen",
         "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty",
         7: "seventy", 8: "eighty", 9: "ninety"}


def num_word(n):
    """0..99 as words ("thirty-four"); anything larger as digits."""
    n = int(n)
    if n < 0 or n >= 100:
        return str(n)
    if n < 20:
        return _ONES[n]
    tens, ones = divmod(n, 10)
    return _TENS[tens] + (f"-{_ONES[ones]}" if ones else "")


def age_word(age, exact=False):
    """An age as the soul would speak of it, or None when it is unknown.

    exact=True (kin, the inner circle): "thirty-four".
    Otherwise a judgement by eye: a child's years are told closely ("about
    seven"), a grown soul's to the nearest five ("about thirty"), the very
    old as "very old". An infant is "an infant"."""
    if age is None:
        return None
    try:
        a = int(age)
    except (TypeError, ValueError):
        return None
    if a < 0:
        return None
    if exact:
        return num_word(a)
    if a < 2:
        return "an infant"
    if a < 20:
        return f"about {num_word(a)}"
    if a >= 90:
        return "very old"
    return f"about {num_word(int(a / 5 + 0.5) * 5)}"


def years_between(dob, today):
    """Whole years from a date of birth to `today`, or None."""
    if not dob or not today:
        return None
    try:
        return today.year - dob.year - ((today.month, today.day)
                                        < (dob.month, dob.day))
    except Exception:
        return None


def posture_word(activity):
    """"standing" | "sitting" | "lying" from an activity string
    (posture.stance_for_activity), or None when the activity says nothing.
    The client's stances warm / stand / work / gaze are all a body on its
    feet."""
    if not activity:
        return None
    try:
        from db import posture
        stance = posture.stance_for_activity(activity)
    except Exception:
        return None
    if not stance:
        return None
    return {"rest": "lying", "seat": "sitting"}.get(stance, "standing")


_LEAD_BEAT_RE = re.compile(r"^(?P<date>\([^)\n]{1,40}\)\s+)?(?:\*[^*\n]{1,240}\*\s*)+")
_HIS_RE = re.compile(r"\b(His|his|himself)\b")


def strip_leading_beats(text):
    """Strip leading `*stage direction*` beats while keeping spoken/factual text."""
    s = str(text or "").strip()
    m = _LEAD_BEAT_RE.match(s) if (s and "*" in s) else None
    rest = s[m.end():].strip() if m else ""
    return ((m.group("date") or "") + rest).strip() if rest else s


def trim_clean(text, cap):
    """Truncate `text` to <= `cap` chars on a sentence or word boundary."""
    s = str(text or "").strip()
    if len(s) <= cap or cap <= 4:
        return s[:cap]
    head, min_sent, best = s[:cap], max(20, int(cap * 0.55)), -1
    for m in re.finditer(r'[.!?]["\']?(?=\s|$)', head):
        if m.end() >= min_sent:
            best = m.end()
    if best > 0:
        return head[:best].strip()
    cut = s[:cap - 3].rsplit(" ", 1)[0].rstrip(",;:- ")
    return (cut + "...") if cut else head


def gender_activity(act, sex):
    """Adapt male-default schedule activity strings ('At his letters') for female souls."""
    if not act or not str(sex or "").strip().lower().startswith("f"):
        return act
    return _HIS_RE.sub(lambda m: {"His": "Her", "his": "her", "himself": "herself"}[m.group(1)], str(act))


# ---------------------------------------------------------------------------
# The clock's neighbours: the next meal, the end of a shift
# ---------------------------------------------------------------------------

def _meal_activities():
    from db.schedule_model import CASTLE_MEAL_HOURS, CASTLE_SECOND_SITTING
    return set(CASTLE_MEAL_HOURS.values()) | set(CASTLE_SECOND_SITTING.values())


def next_meal_clock(now_min, *, is_town=False):
    """ONE shared meal clock for every soul at `now_min` (castle board or town hearth)."""
    now_i = int(now_min or 0)
    today, base_hour = de.date_of_abs(now_i), now_i // 60
    if is_town:
        from db import needs as _needs_mc
        hours_map = {h: None for h in _needs_mc.TOWN_MEAL_HOURS}
    else:
        from db.schedule_model import CASTLE_MEAL_HOURS as hours_map
    for k in range(0, 25):
        absm = (base_hour + k) * 60
        h = (absm % 1440) // 60
        if h in hours_map:
            res = {"name": hours_map[h], "meal": "dinner" if h < 14 else "supper",
                   "hour": h, "room_role": None if is_town else "great_hall",
                   "minutes_away": max(0, absm - now_i),
                   "tomorrow": de.date_of_abs(absm) != today, "now": k == 0}
            if is_town:
                res["room_name"] = None
            return res
    return None


def next_meal(role_key, cid, now_min, *, is_town=False):
    """The next sitting at the board at `now_min`, routed through `next_meal_clock`."""
    try:
        return next_meal_clock(now_min, is_town=is_town)
    except Exception:
        return None


def shift_end(role_key, cid, hour):
    """The hour (0-23, or 24) the soul's present shift ends, or None when she
    has no post or is not inside its hours. CASTLE_DAY's own end hour; a
    guard's end is her watch's (dawn 6-14, day 14-22, night 22-6)."""
    from db.schedule_model import CASTLE_DAY, _watch_shift, _on_watch
    plan = CASTLE_DAY.get(role_key) if role_key else None
    if not plan:
        return None
    start, end, room_role, _act = plan
    if room_role == "@watch":
        if not _on_watch(cid, hour):
            return None
        return (14, 22, 6)[_watch_shift(cid)]
    return int(end) if start <= hour < end else None


# ---------------------------------------------------------------------------
# Station against station
# ---------------------------------------------------------------------------

def station_word(roles):
    """What a person IS by their roles ("steward", "handmaid") lower-cased,
    or None for a soul whose roles name nothing but a bracket (the lord's
    own kin carry none)."""
    try:
        from db.masked_presence import CONTAINER_ROLES
    except Exception:
        CONTAINER_ROLES = ("Resident", "Household", "Player", "Liege",
                           "Shadow")
    # "Contact" is a bracket too: it says how the world came by the soul (a
    # far-off acquaintance minted at the forge), never what she is.
    for r in roles or ():
        if r and r not in CONTAINER_ROLES and r != "Contact":
            return str(r).lower()
    return None


def rank_score(rank, is_noble):
    """A coarse, deterministic standing for comparing two souls of one keep:
    the roster's own ladder (family 5 > officer 4 > courtier 3 > skilled and
    garrison 2 > low 1), with a noble who is not the ruling family held at
    least a half-step above the officers. Nobility counts for more than a
    post, and a post for more than a bare commoner. None for a commoner with
    no household rank (outside the keep): there is nothing to compare."""
    if rank is None and not is_noble:
        return None
    s = float(de._RANK_ORDER.get(rank, 1))
    if is_noble and rank != "family":
        s = max(s, 4.5)
    return s


def rank_rel(mine, theirs):
    """"outranks you" | "beneath you" | "your equal" from two rank_scores, or
    None when `theirs` is None (an unranked commoner outside the household:
    nothing honest to say)."""
    if mine is None or theirs is None:
        return None
    if theirs > mine:
        return "outranks you"
    if theirs < mine:
        return "beneath you"
    return "your equal"


_SPOUSE_WORDS = frozenset({"wife", "husband", "spouse"})

_GRUDGE_OVER = {
    "harsh_master": "cruel treatment at their hands",
    "meal_quarrel": "a quarrel at table",
    "petty_quarrel": "a petty quarrel",
    "insult_beat": "an insult paid in public",
    "bitter envy": "bitter envy of what they are",
    "jealousy": "their eyes turning elsewhere",   # jealousy J2 (Opus's text): the ground of a jealous confrontation
}


def grudge_over_words(over):
    """The plain ground of a grudge: the drama beat keys the idle snapshot
    stores are not words; a rivalry's dealt ground already is."""
    return _GRUDGE_OVER.get(over, over)


# ---------------------------------------------------------------------------
# The faith, the traits
# ---------------------------------------------------------------------------

def _split_top(text):
    """Split on commas that are not inside parentheses."""
    out, depth, cur = [], 0, []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur).strip())
    return [x for x in out if x]


_TRAILING_NOTE = re.compile(r"\.\s*\((?P<note>[^)]*)\)\s*\.?\s*$")


def moral_lists(rel_in):
    """{"id", "name", "sins": [...], "virtues": [...], "not_sins": str | None}
    from the faith's moral_code, or None when the faith is unknown. `rel_in`
    is a religion id or a faith's name. The catalog keeps each as one
    sentence; this splits it at its top-level commas (a parenthesis belongs to
    its item) and lifts a trailing "(... are NOT sins)" note out of the sins
    into `not_sins`."""
    try:
        from db import religion_catalog as _rc
        if not rel_in:
            return None
        rid = (_rc.id_for_name(rel_in) if rel_in in _rc._NAME_TO_ID
               else _rc.resolve_id(rel_in))
        entry = _rc.CATALOG.get(rid) or {}
        mc = entry.get("moral_code") or {}
        fname = entry.get("name")
    except Exception:
        return None

    def items(text):
        text = (text or "").strip()
        note = None
        m = _TRAILING_NOTE.search(text)
        if m:
            note = m.group("note").strip()
            text = text[:m.start()]
        text = text.rstrip(". ").strip()
        return _split_top(text), note

    sins, sin_note = items(mc.get("sins"))
    virtues, _vn = items(mc.get("virtues"))
    not_sins = (mc.get("not_sins") or "").strip() or None
    if sin_note:
        not_sins = f"{not_sins} {sin_note}".strip() if not_sins else sin_note
    return {"id": rid, "name": fname, "sins": sins, "virtues": virtues,
            "not_sins": not_sins}


def trait_play_lines(visible, hidden):
    """What each trait this soul holds makes her do (trait_play's own second-
    person text), as DATA: [{"trait", "hidden": bool, "line"}], visible traits
    first. A trait with no acting note is left out - the table is the source
    of truth."""
    try:
        from db import trait_play as _tp
    except Exception:
        return []
    out = []
    for t in visible or []:
        if t in _tp.VISIBLE:
            out.append({"trait": t, "hidden": False, "line": _tp.VISIBLE[t]})
    for t in hidden or []:
        if t in _tp.HIDDEN:
            out.append({"trait": t, "hidden": True, "line": _tp.HIDDEN[t]})
    return out


# The temp traits that are a soul's HEALTH (the festering three are the
# physician's; the rest ride beside them).
HEALTH_TEMPS = ("Wounded", "Ill", "Feverish", "Convalescing", "Drained",
                "Sun-sick")


def ailments_of(active_temps):
    """The names of the health temp traits among the soul's active ones."""
    out = []
    for t in active_temps or ():
        nm = (t or {}).get("trait")
        if nm in HEALTH_TEMPS and nm not in out:
            out.append(nm)
    return out


def ailment_details_of(active_temps):
    """{trait_name: detail} for active health temp traits carrying a detail."""
    out = {}
    for t in active_temps or ():
        if isinstance(t, dict):
            nm, det = str(t.get("trait") or "").strip(), str(t.get("detail") or "").strip()
            if nm in HEALTH_TEMPS and det and nm != "Sun-sick":
                out.setdefault(nm, det)
    return out


def non_health_temps_of(active_temps):
    """Deduplicated active non-health temp trait dicts (Drunk, Grieving, Pregnant...)."""
    out, seen = [], set()
    for t in active_temps or ():
        if isinstance(t, dict):
            nm = str(t.get("trait") or "").strip()
            if nm and nm not in HEALTH_TEMPS and nm not in seen:
                seen.add(nm)
                out.append({"trait": nm, "detail": str(t.get("detail") or "").strip()})
    return out


def read_ailments(conn, cid, now_min):
    """The soul's active health temp traits, read straight off the
    Character.temp_traits column (one query; the needs cards, the pregnancy
    and the withdrawal that temp_traits_engine.get_active_temp_traits deals
    on top are not health and are not read). [] on any failure.

    Read here, not taken from the snapshot's rich-profile block: that block
    aborts at `affect.get_mood` (which has never existed) before it reaches
    its own get_active_temp_traits call, so a Wounded soul's wound never
    arrived at the prompt through it."""
    try:
        res = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.temp_traits",
                    {"id": cid})
        raw = res[0][0] if res else None
        items = json.loads(raw) if raw else []
    except Exception as exc:
        print(f"[snapshot] ailments skipped for {cid}: {exc}")
        return []
    return ailments_of([t for t in items if isinstance(t, dict)
                        and int(t.get("until_min") or 0) > now_min])


# ---------------------------------------------------------------------------
# The room
# ---------------------------------------------------------------------------

# Rooms that are public by what they ARE, for a room whose blob carries no
# privacy grade (a town house, a venue).
_PUBLIC_ROLES = frozenset({
    "great_hall", "kitchen", "courtyard", "inner_court", "kitchen_court",
    "gate_passage", "outer_gate", "chapel", "council", "war_room", "stables",
    "kennels", "mews", "bakehouse", "brewhouse", "servery", "buttery",
    "pantry", "larder", "laundry", "armoury", "counting", "stairs",
    "battlements", "porter_lodge", "gatehouse", "pleasance", "servants_hall",
    "long_gallery", "library", "parlour"})


def room_facts(conn, room_id, me_id, my_bed, roster_by_cid, player_id,
               player_name):
    """(room_owner, room_public) for the room a soul stands in.

    room_public: True for a room open to the household (blob `privacy` 0, or
    by its role where the blob carries no grade - a town house, a venue),
    False for a chamber, a lodging or a barracks, None when neither can say.
    room_owner: None for a public room - the grooms who sleep on pallets in
    the great hall do not OWN it - and for a room nobody owns; else {"own":
    True when this soul sleeps here (her bed is here, or she is among its
    owners), "owners": [names, at most six]}.
    One query for the room's blob, one more only for owners the roster does
    not know."""
    if not room_id:
        return None, None
    try:
        from db import door_locks
        row = door_locks._room_row(conn, room_id)
    except Exception as exc:
        print(f"[snapshot] room facts skipped: {exc}")
        return None, None
    if row is None:
        return None, None
    blob = row.get("blob") or {}
    owners = [c for c in (blob.get("owner_cids") or []) if c]
    public = None
    if "privacy" in blob:
        try:
            public = int(blob.get("privacy") or 0) == 0
        except (TypeError, ValueError):
            public = None
    if public is None:
        if blob.get("room_role") in _PUBLIC_ROLES:
            public = True
        elif owners:
            public = False
    if public or not (owners or (my_bed and my_bed == room_id)):
        return None, public
    names, unknown = [], []
    for c in owners:
        if c == player_id:
            names.append(player_name)
        elif c in roster_by_cid:
            names.append(roster_by_cid[c]["name"])
        else:
            unknown.append(c)
    if unknown:
        try:
            for _cid, nm in _rows(
                    conn, "MATCH (c:Character) WHERE c.id IN $ids "
                          "RETURN c.id, c.name", {"ids": unknown}):
                if nm:
                    names.append(nm)
        except Exception:
            pass
    return ({"own": bool((my_bed and my_bed == room_id) or me_id in owners),
             "owners": names[:6]}, public)


# ---------------------------------------------------------------------------
# Schemes and courtships
# ---------------------------------------------------------------------------

def scheme_of(conn, th, roster_by_cid, now_min):
    """The soul's own scheme as data, from the active drama thread she is the
    subject of (the snapshot's `my_arc`), or None.

    {"kind": the template key ("feud", "poison_plot", ...), "target": name,
    "days_since": whole days since it began, "next_beat": {"key", "in_days",
    "what"} - the first beat still to come that has not yet been staged, the
    very lookup `_execute`'s advance_plot branch makes (read-only), or None;
    "what" is the world's own journal line for that beat}."""
    if not th:
        return None
    try:
        today = de.date_of_abs(now_min)
        created = th.get("created_date")
        days_since = (today - created).days if created else None
        tid = th["id"]
        target = None
        if th.get("target_id"):
            m = roster_by_cid.get(th["target_id"])
            target = (m or {}).get("name") or (
                (th.get("detail_obj") or {}).get("cast", {}).get("b_name"))
        nxt = None
        if created:
            plan = de._thread_beat_plan({"id": tid,
                                         "template_key": th["template_key"]})
            for idx, (off, tmpl) in enumerate(plan):
                beat_day = created + timedelta(days=off)
                if beat_day > today:
                    if de._event_exists(conn, f"{tid}_b{idx}"):
                        continue
                    what = ((de.TEMPLATES.get(tmpl) or {}).get("text") or {}
                            ).get("journal") or tmpl.replace("_", " ")
                    nxt = {"key": tmpl, "in_days": (beat_day - today).days,
                           "what": what}
                    break
        return {"kind": th["template_key"], "target": target,
                "days_since": days_since, "next_beat": nxt}
    except Exception as exc:
        print(f"[snapshot] scheme skipped: {exc}")
        return None


def courtship_of(conn, fort_id, cid, now_min):
    """The soul's active romance arc (romance_engine, type romance_arc), or
    None: {"with": name, "with_cid", "role": "courter" | "courtee",
    "dates_so_far": int, "next_date_in": whole hours (0 when it is due) or
    None, "affair": bool}. A courtship is NOT a drama thread - `ctx["arc"]`
    never sees it (plan bug 3)."""
    try:
        from db import romance_engine
        for arc in romance_engine._load_arcs(conn, fort_id):
            if cid not in (arc["courter"], arc["courtee"]):
                continue
            det = arc.get("detail") or {}
            courter = cid == arc["courter"]
            nxt = det.get("next_date_min")
            in_h = None
            if nxt is not None:
                try:
                    in_h = max(0, (int(nxt) - now_min + 59) // 60)
                except (TypeError, ValueError):
                    in_h = None
            return {"with": (det.get("courtee_name") if courter
                             else det.get("courter_name")),
                    "with_cid": arc["courtee"] if courter else arc["courter"],
                    "role": "courter" if courter else "courtee",
                    "dates_so_far": int(det.get("dates") or 0),
                    "next_date_in": in_h,
                    "affair": bool(det.get("affair"))}
    except Exception as exc:
        print(f"[snapshot] courtship skipped: {exc}")
    return None


# ---------------------------------------------------------------------------
# Memories: recent (deduped) and older (relevant first)
# ---------------------------------------------------------------------------

_WORD = re.compile(r"[a-z']{4,}")
_STOP = frozenset({
    "that", "this", "with", "from", "have", "your", "them", "they", "their",
    "what", "when", "where", "will", "would", "could", "should", "into",
    "than", "then", "there", "were", "been", "being", "some", "such", "more",
    "most", "make", "made", "find", "keep", "take", "about", "after", "before",
    "again", "still", "other", "which", "while", "himself", "herself"})


def _norm_memory(text, name_parts):
    """A memory's text as a dedupe key: lower-cased, the soul's own name
    taken out, digits and punctuation gone, whitespace collapsed. The same
    act in the same place keys the same; a different place or person does
    not."""
    t = (text or "").lower()
    for part in name_parts:
        if len(part) >= 2:
            t = re.sub(r"(?<![a-z])" + re.escape(part.lower()) + r"(?![a-z])",
                       " ", t)
    t = re.sub(r"[^a-z' ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _goal_words(goals):
    out = set()
    for g in goals or ():
        for w in _WORD.findall(str(g or "").lower()):
            if w not in _STOP:
                out.add(w)
    return out


def split_memories(records, today, name_parts, listed_cids, goals,
                   recent_cap=6, older_cap=4):
    """(recent, older) from the soul's memory records.

    A record: {"id", "kind", "text", "date", "time", "importance",
    "resonance", "about": [cids]}. `recent` is today and yesterday, deduped
    on the normalised text (the soul's idle chronicle repeats "goes to the X
    to find company" by the dozen) keeping the LATEST of each with a `count`,
    capped, the weightiest kept when it is cut and listed newest first.
    `older` is everything else, up to four: those that are ABOUT someone in
    the person lines or touch a goal first, then by weight (importance and
    resonance, thinned by age).

    Each item: {"id", "text" (as written), "dated" (with its date in front),
    "date" ISO or None, "count", "about", "importance", "kind"}. The text is
    never rewritten."""
    from db import when as _when
    recents, olds = [], []
    for r in records:
        d = r.get("date")
        age = (today - d).days if d else None
        (recents if (age is not None and age <= 1) else olds).append(r)

    def sortkey(r):
        d = r.get("date")
        return (d.toordinal() if d else 0, r.get("time") or 0)

    def weight(r):
        imp = r.get("importance")
        res = r.get("resonance")
        return ((5 if imp is None else imp) + (5 if res is None else res))

    def item(r, count=1):
        d = r.get("date")
        text = trim_clean(strip_leading_beats(r.get("text") or ""), 200)
        return {"id": r.get("id"), "text": text,
                "dated": _when.dated(text, d), "date": d.isoformat() if d else None,
                "count": count, "about": list(r.get("about") or ()),
                "importance": r.get("importance"), "kind": r.get("kind")}

    groups = {}
    for r in recents:
        key = _norm_memory(r.get("text"), name_parts) or f"@{r.get('id')}"
        g = groups.setdefault(key, {"latest": r, "count": 0})
        g["count"] += 1
        if sortkey(r) > sortkey(g["latest"]):
            g["latest"] = r
    deduped = [(g["latest"], g["count"]) for g in groups.values()]
    if len(deduped) > recent_cap:
        deduped.sort(key=lambda t: (-weight(t[0]), -sortkey(t[0])[0],
                                    -sortkey(t[0])[1], str(t[0].get("id"))))
        deduped = deduped[:recent_cap]
    deduped.sort(key=lambda t: (-sortkey(t[0])[0], -sortkey(t[0])[1],
                                str(t[0].get("id"))))
    recent = [item(r, c) for r, c in deduped]

    gw = _goal_words(goals)
    listed = set(listed_cids or ())

    def relevance(r):
        rel = 0
        if listed and (set(r.get("about") or ()) & listed):
            rel += 2
        if gw and (set(_WORD.findall(str(r.get("text") or "").lower())) & gw):
            rel += 1
        return rel

    def decayed(r):
        d = r.get("date")
        days = max(0, (today - d).days) if d else 0
        return _recall.score(5 if r.get("importance") is None
                             else r.get("importance"), days,
                             5 if r.get("resonance") is None
                             else r.get("resonance"))

    # Core memories (importance 8+) never fade and take the older slots first
    # - the death of a child outranks any relevance to the room.
    olds.sort(key=lambda r: (not _recall.is_core(r.get("importance")),
                             -relevance(r), -decayed(r), str(r.get("id"))))
    older = [item(r) for r in olds[:older_cap]]
    return recent, older


# ---------------------------------------------------------------------------
# News routed onto the people it is about
# ---------------------------------------------------------------------------

def route_news(items, named):
    """(by_cid, rest): which of the soul's first-hand news items are about
    someone she has a person line for. `named` is [(cid, name)] of the people
    listed; an item that carries a listed person's FULL name (whole words,
    case-blind) rides that person's line - every such person's, when it names
    two - and leaves `rest`. What no line claims stays in `rest`, in order."""
    by_cid, rest = {}, []
    pats = [(cid, re.compile(r"(?<!\w)" + re.escape(name.lower()) + r"(?!\w)"))
            for cid, name in named if name]
    for it in items or []:
        low = str(it).lower()
        hit = False
        for cid, pat in pats:
            if pat.search(low):
                by_cid.setdefault(cid, []).append(it)
                hit = True
        if not hit:
            rest.append(it)
    return by_cid, rest


# ---------------------------------------------------------------------------
# Batched readers - one query per relation for the whole listing
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class _Everyone:
    """A stand-in roster that contains every id - lets `_kin_in_fort`, which
    filters its kin to a roster, hand back ALL of a soul's kin."""

    def __contains__(self, _item):
        return True


EVERYONE = _Everyone()


def _score_map(conn, me, ids, table, outgoing):
    """{other_id: score} of one feeling edge between `me` and the ids."""
    if not ids:
        return {}
    arrow = ("MATCH (a:Character {id: $me})-[r:%s]->(b:Character) "
             if outgoing else
             "MATCH (b:Character)-[r:%s]->(a:Character {id: $me}) ") % table
    out = {}
    for oid, score in _rows(conn, arrow + "WHERE b.id IN $ids "
                                          "RETURN b.id, r.score",
                            {"me": me, "ids": list(ids)}):
        out[oid] = int(score or 0)
    return out


def _esteem_map(conn, me, ids):
    """{other_id: {'score', 'admires', 'reproach'}} from outgoing ESTEEM_OF."""
    ids = [i for i in dict.fromkeys(ids) if i]
    if not ids:
        return {}
    try:
        rows = _rows(conn, "MATCH (a:Character {id: $me})-[r:ESTEEM_OF]->(b:Character) "
                           "WHERE b.id IN $ids RETURN b.id, r.score, "
                           "coalesce(r.admires, false), coalesce(r.reproach, false)",
                     {"me": me, "ids": ids})
    except Exception:
        try:
            rows = [(r[0], r[1], False, False) for r in _rows(
                conn, "MATCH (a:Character {id: $me})-[r:ESTEEM_OF]->(b:Character) "
                      "WHERE b.id IN $ids RETURN b.id, r.score", {"me": me, "ids": ids})]
        except Exception as exc:
            print(f"[snapshot] ESTEEM_OF batch skipped: {exc}")
            return {}
    return {o: {"score": int(s or 0), "admires": bool(a), "reproach": bool(p)}
            for o, s, a, p in rows}


def esteem_word(score=0, admires=False, reproach=False):
    """Word phrase for outgoing ESTEEM_OF (None when neutral with no flags)."""
    if reproach: return "a living reproach — you envy what they are"
    if admires: return "you deeply admire them"
    v = int(score or 0)
    return ("beneath contempt by your measure" if v <= -40 else
            "wanting by your measure" if v <= -15 else
            "all you hold a person should be" if v >= 40 else
            "creditable by your measure" if v >= 15 else None)


def _esteem_rec(b, cid):
    es = (b.esteem or {}).get(cid)
    return ({**es, "word": esteem_word(es["score"], es["admires"], es["reproach"])}
            if es else None)


class Bulk:
    """Everything the person lines need, read once for the whole listing.

    `chars`   {cid: {roles, noble, serves, stress, dob, dead, name, gender,
              visible}}  (`visible`: their visible traits, for the read)
    `to_me`   {kind: {cid: score}}   her OWN feelings toward each (exact)
    `from_me` {kind: {cid: score}}   each one's feelings toward HER
    `esteem`  {cid: {score, admires, reproach}}  her outgoing ESTEEM_OF
    `married` {cid: [spouse names]}
    `rivals`  {cid}                  IS_RIVAL, undirected
    `recall`  {cid: one memory text} her most important memory of each
    """

    def __init__(self):
        self.chars, self.to_me, self.from_me = {}, {}, {}
        self.esteem = {}
        self.married, self.rivals, self.recall = {}, set(), {}


KINDS = (("opinion", "OPINION_OF"), ("trust", "TRUST_OF"),
         ("fear", "FEAR_OF"), ("attraction", "ATTRACTION_TO"))


def gather(conn, me, ids, *, extra_esteem=()):
    """Read the batch for `ids` (a list of cids, `me` included or not - the
    soul's own row rides along for her serves_cid). 12 queries whatever the
    size of the room: one for the characters, four feelings each way, one
    for marriages, one for rivals, one for recollections."""
    b = Bulk()
    ids = [i for i in dict.fromkeys(ids) if i]
    allq = list(dict.fromkeys(ids + [me]))
    base = ("MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.roles, "
            "coalesce(c.is_noble, false), %s, coalesce(c.stress, 0), c.dob, "
            "coalesce(c.is_dead, false), c.name, c.gender, "
            "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []), "
            "coalesce(c.outlook, 50), %s, coalesce(c.sexuality, '')")
    try:
        try:
            rows = _rows(conn, base % ("coalesce(c.serves_cid, '')",
                                       "coalesce(c.temp_traits, '[]')"),
                         {"ids": allq})
        except Exception:
            try:
                rows = _rows(conn, base % ("coalesce(c.serves_cid, '')", "'[]'"),
                             {"ids": allq})
            except Exception:
                # A world from before serves_cid: nobody serves anybody.
                rows = _rows(conn, base % ("''", "'[]'"), {"ids": allq})
    except Exception as exc:
        print(f"[snapshot] character batch skipped: {exc}")
        rows = []
    for r in rows:
        b.chars[r[0]] = {"roles": list(r[1] or []), "noble": bool(r[2]),
                         "serves": r[3] or "", "stress": int(r[4] or 0),
                         "dob": r[5], "dead": bool(r[6]), "name": r[7],
                         "gender": r[8], "visible": list(r[9] or []),
                         "hidden": list(r[10] or []),
                         "outlook": int(r[11] if r[11] is not None else 50),
                         "temp_traits": r[12] or "[]",
                         "sexuality": r[13] or ""}
    for kind, table in KINDS:
        try:
            b.to_me[kind] = _score_map(conn, me, ids, table, True)
            b.from_me[kind] = _score_map(conn, me, ids, table, False)
        except Exception as exc:
            print(f"[snapshot] {table} batch skipped: {exc}")
            b.to_me[kind], b.from_me[kind] = {}, {}
    b.esteem = _esteem_map(conn, me, list(ids) + [x for x in (extra_esteem or ()) if x])
    if ids:
        try:
            for a, _bid, nm in _rows(
                    conn, "MATCH (a:Character)-[:MARRIED_TO]-(s:Character) "
                          "WHERE a.id IN $ids RETURN a.id, s.id, s.name",
                    {"ids": ids}):
                if nm:
                    b.married.setdefault(a, [])
                    if nm not in b.married[a]:
                        b.married[a].append(nm)
        except Exception as exc:
            print(f"[snapshot] marriage batch skipped: {exc}")
        try:
            b.rivals = {r[0] for r in _rows(
                conn, "MATCH (a:Character {id: $me})-[:IS_RIVAL]-"
                      "(x:Character) WHERE x.id IN $ids RETURN DISTINCT x.id",
                {"me": me, "ids": ids})}
        except Exception as exc:
            print(f"[snapshot] rival batch skipped: {exc}")
        try:
            top = {}
            for xid, mid, text, imp in _rows(
                    conn, "MATCH (a:Character {id: $me})-[:HAS_MEMORY]->"
                          "(m:MemoryNode)-[:ABOUT_CHARACTER]->(x:Character) "
                          "WHERE x.id IN $ids AND m.subjective_summary <> '' "
                          "AND NOT coalesce(m.memory_type, 'long_term') IN ['edge_history', 'short_term'] "
                          "RETURN x.id, m.id, m.subjective_summary, "
                          "m.importance", {"me": me, "ids": ids}):
                k = (-(imp if imp is not None else 0), str(mid))
                if xid not in top or k < top[xid][0]:
                    top[xid] = (k, trim_clean(strip_leading_beats(text), 120))
            b.recall = {k: v[1] for k, v in top.items()}
        except Exception as exc:
            print(f"[snapshot] recollection batch skipped: {exc}")
    return b


# ---------------------------------------------------------------------------
# The person lines
# ---------------------------------------------------------------------------

def _strain(stress):
    if stress >= 90:
        return "close to breaking"
    if stress >= 70:
        return "visibly strained"
    return None


def _feelings(b, cid):
    return (b.to_me["opinion"].get(cid, 0), b.to_me["trust"].get(cid, 0),
            b.to_me["fear"].get(cid, 0), b.to_me["attraction"].get(cid, 0))


def _their_regard(b, cid, tier=1, seed="", reader_traits=(),
                  nuanced_attraction=False):
    """Their feelings toward this soul as she READS them (feel_words.read_of:
    rolled within a spread by familiarity tier — wide for an acquaintance,
    tight for the inner circle — and weighed by the traits of both: how much
    they show, how well she reads), worded. It can be wrong."""
    other_traits = (b.chars.get(cid) or {}).get("visible") or ()
    reads = {}
    for ax in ("opinion", "trust", "fear", "attraction"):
        reads[ax] = feel_words.read_of(b.from_me[ax].get(cid, 0), tier,
                                       f"{seed}|{ax}", ax, reader_traits,
                                       other_traits)
    # An axis never formed reads None (feel_words: no feeling, no read).
    w = {ax: (feel_words.word(ax, rd[0]) if rd else None)
         for ax, rd in reads.items()}
    if nuanced_attraction and w["attraction"] is not None:
        w["attraction"] = feel_words.nuance_attraction_word(
            w["attraction"], nuanced=True, toward_you=True)
    w["opinion_range"] = ([reads["opinion"][1], reads["opinion"][2]]
                          if reads["opinion"] else None)
    w["tier"] = int(tier or 0)
    return w


def elsewhere_order(me, player_id, here_ids, people, lover, spouse, grudge,
                    flames, friends, kin_all, limit=60, pinned=()):
    """The ordered, de-duplicated candidates for ELSEWHERE IN THE KEEP, each
    {"cid", "name"}: pinned note/plot/pursuit targets first, then the people
    she can NAME (the target resolver reads ctx["people"]), then her lover,
    spouse, grudge, the drawn-to, her friends and the rest of her kin. Never
    herself, the lord, or anyone beside her."""
    seen = {me, player_id} | set(here_ids or ())
    cands = (list(pinned or ()) + list(people or ())
             + ([lover] if lover else [])
             + ([{"cid": spouse.get("cid"), "name": spouse.get("name")}]
                if spouse else [])
             + ([grudge] if grudge else []) + list(flames or ())
             + list(friends or ()) + list(kin_all or ()))
    out = []
    for c in cands:
        cid = (c or {}).get("cid")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        out.append({"cid": cid, "name": c.get("name")})
    return out[:limit]


def build_people_lines(b, *, me, member, my_noble, my_age, today, kin_all,
                       spouse, friends, lover, grudge, flames, else_order,
                       co_present, co_tiers, guest_ages, roster_by_cid,
                       locations, riders, away_cids, overrides, busy,
                       activity_of, asleep_of, player_id, player_name,
                       player_beside, player_audience, opinion_of_player,
                       fear_of_player, player_grudge, elsewhere_cap=24,
                       servants_here=False, attraction_to_player=0,
                       mood_of=None, player_gender=None, player_title=None,
                       player_age=None):
    """{"beside": [...], "elsewhere": [...], "more_beside": int,
    "more_elsewhere": int} - one dict per person, per plan C's PERSON LINE.

    A line (beside; elsewhere carries the same minus the five marked *):
      cid, name (None for a stranger), shown (the name, or the described
      figure), stranger, is_guest, age_word, sex, station, rank, noble,
      rank_rel, commandable, commandable_why, ties [{"kind","word"(,"over")}],
      married_to [names], feel {opinion, trust, fear, attraction: word|None},
      their_regard {opinion, opinion_range, trust, fear, attraction}|None,
      recollection, known [news items - filled by the caller],
      *activity, *posture, *asleep, *busy, *strain, *mood  (beside only)
      in_keep, seekable                                    (elsewhere only)
    `known` is left empty here; the caller routes the news onto it
    (route_news) once both lists exist."""
    my_rank = member.get("rank")
    my_score = rank_score(my_rank, my_noble)
    my_char = b.chars.get(me) or {}
    my_serves = my_char.get("serves") or ""
    my_sex = my_char.get("gender") or member.get("gender") or ""
    my_sexuality = my_char.get("sexuality") or ""

    kin_tie = {k["cid"]: k["tie"] for k in kin_all}
    blood_kin_ids = {cid_k for cid_k, w_k in kin_tie.items() if w_k not in _SPOUSE_WORDS}
    flame_by_cid = {f["cid"]: f for f in (flames or ()) if isinstance(f, dict) and f.get("cid")}
    friend_ids = {f["cid"] for f in (friends or ())}
    lover_id = (lover or {}).get("cid")
    spouse_id = (spouse or {}).get("cid")
    betrothed = bool((spouse or {}).get("betrothed"))
    promised = bool((spouse or {}).get("promised"))

    def ties_for(cid, ch):
        ties = []
        if cid in kin_tie:
            w = kin_tie[cid]
            ties.append({"kind": "spouse" if w in _SPOUSE_WORDS else "kin",
                         "word": w})
        if spouse_id == cid:
            if promised:
                # The minor fence: a promise with a child in it is a fact of
                # the houses, not a bond - and not on the lord's line.
                ties.append({"kind": "promised",
                             "word": "promised in marriage by the houses"})
            elif betrothed:
                ties.append({"kind": "betrothed", "word": "betrothed"})
            elif not any(t["kind"] == "spouse" for t in ties):
                ties.append({"kind": "spouse", "word": "spouse"})
        if lover_id == cid:
            ties.append({"kind": "lover", "word": "lover"})
        if cid in friend_ids:
            ties.append({"kind": "friend", "word": "friend"})
        if grudge and grudge.get("cid") == cid:
            over = grudge_over_words(grudge.get("over"))
            kind = "grudge" if grudge.get("over") in _GRUDGE_OVER else "rival"
            ties.append({"kind": kind, "word": kind, "over": over})
        elif cid in b.rivals:
            try:
                from db.edge_memory_engine import _rivalry_ground
                over = _rivalry_ground(me, cid, conn)
            except Exception:
                over = None
            t = {"kind": "rival", "word": "rival"}
            if over:
                t["over"] = over
            ties.append(t)
        if cid in flame_by_cid:
            if flame_by_cid[cid].get("conflicted"):
                ties.append({"kind": "flame", "word": "conflicted pull", "conflicted": True})
            else:
                ties.append({"kind": "flame", "word": "drawn to"})
        if ch.get("serves") == me:
            role = station_word(ch.get("roles"))
            ties.append({"kind": "attendant",
                         "word": f"your {role}" if role else "your attendant"})
        if my_serves and my_serves == cid:
            ties.append({"kind": "master", "word": "the one you serve"})
        return ties

    # THE LORD'S OWN TIES to her: he is kin to some souls (Angharad's son is
    # the Count), a spouse or a lover to others - the same words `ties_for`
    # deals everyone else. Only these four bonds ride his line: his station
    # ("the lord") and any grudge are already on it, and the other ties (a
    # friend, an attendant who serves him) are not his line's to carry.
    lord_ties = [t for t in ties_for(player_id, {})
                 if t["kind"] in ("kin", "spouse", "betrothed", "lover")]

    def base_line(cid, name, shown, stranger, tier, is_guest, age_years):
        ch = b.chars.get(cid) or {}
        member_o = roster_by_cid.get(cid) or {}
        noble = bool(ch.get("noble"))
        rank = member_o.get("rank")
        is_kin = cid in kin_tie
        exact = (not stranger) and (is_kin or tier >= 2)
        line = {"cid": cid, "name": None if stranger else name,
                "shown": shown, "stranger": bool(stranger),
                "is_guest": bool(is_guest),
                "age": age_years,
                "age_word": age_word(age_years, exact=exact),
                "sex": ch.get("gender") or member_o.get("gender") or None}
        if stranger:
            line.update({"station": None, "rank": None, "noble": None,
                         "rank_rel": None, "commandable": False,
                         "commandable_why": None, "ties": [],
                         "married_to": None, "known": [],
                         "recollection": None})
            w = feel_words.words_of(*_feelings(b, cid))
            w["opinion"] = None
            w["trust"] = None
            line["feel"] = w
            line["esteem"] = None
            line["their_regard"] = None
            return line
        # ONE rule for "yours to command", shared with the sending-out
        # mechanic (send_out.commands): what this line tells the model is
        # exactly whom the world then sends out. `servants_here`: whether the
        # household's servants leave the room she stands in.
        can, why = send_out.commands(
            me, cid, other_serves=ch.get("serves"), other_rank=rank,
            other_noble=noble, commander_noble=my_noble,
            commander_housed=me in roster_by_cid,
            other_housed=cid in roster_by_cid, servants_here=servants_here)
        # Standing against standing is for the household's own ladder: nobody
        # weighs her daughter, her husband or her betrothed that way.
        close = is_kin or cid == spouse_id
        other_sex = ch.get("gender") or member_o.get("gender") or ""
        other_sexuality = ch.get("sexuality") or ""
        is_blood_kin = cid in blood_kin_ids
        ori_ok = feel_words.orientation_matches(my_sexuality, my_sex, other_sex)
        own_nuanced = is_blood_kin or (not ori_ok)
        oth_nuanced = is_blood_kin or (not feel_words.orientation_matches(other_sexuality, other_sex, my_sex))
        feel_vals = _feelings(b, cid)
        line.update({
            "station": station_word(ch.get("roles") or member_o.get("roles")),
            "rank": rank, "noble": noble,
            "rank_rel": (None if close else
                         rank_rel(my_score, rank_score(rank, noble))),
            "commandable": can, "commandable_why": why,
            "ties": ties_for(cid, ch),
            "married_to": ((b.married.get(cid) or None)
                           if (tier >= 1 or is_kin) else None),
            "feel": feel_words.words_of(*feel_vals, nuanced_attraction=own_nuanced),
            "esteem": _esteem_rec(b, cid),
            "their_regard": _their_regard(b, cid, tier, f"{me}|{cid}|{today}",
                                          member.get("traits") or (),
                                          nuanced_attraction=oth_nuanced),
            "recollection": b.recall.get(cid),
            "known": []})
        if own_nuanced and feel_vals[3] >= 60:
            line["conflicted_pull_cue"] = feel_words.conflicted_pull_cue(
                immediate_kin=is_blood_kin, orientation_mismatch=not ori_ok)
        return line

    beside, here_ids = [], set()
    for p in co_present:
        if p.get("is_player"):
            continue
        cid = p["cid"]
        here_ids.add(cid)
        ch = b.chars.get(cid) or {}
        is_guest = cid not in roster_by_cid
        age = guest_ages.get(cid) if is_guest else years_between(
            ch.get("dob"), today)
        tier = int((co_tiers or {}).get(cid) or 0)
        line = base_line(cid, p.get("name"), p.get("shown") or p.get("name"),
                         p.get("stranger"), tier, is_guest, age)
        if not p.get("stranger") and p.get("memory"):
            line["recollection"] = p["memory"]
        m = roster_by_cid.get(cid)
        act = None if (cid in overrides or not m) else activity_of(m)
        line["activity"] = gender_activity(act, line.get("sex"))
        line["posture"] = posture_word(act)
        line["asleep"] = bool(m and asleep_of(m))
        line["busy"] = cid in busy
        line["strain"] = _strain(int(ch.get("stress") or 0))
        if line["asleep"]:
            line["mood"] = None
        elif isinstance(mood_of, dict):
            line["mood"] = mood_of.get(cid) or None
        elif callable(mood_of):
            line["mood"] = mood_of(cid) or None
        elif cid in b.chars:
            import sys as _sys_sf
            _m_sf = _sys_sf.modules.get("main")
            line["mood"] = (_m_sf.mood_for(
                {"id": cid, "visible_traits": ch.get("visible") or [],
                 "hidden_traits": ch.get("hidden") or [],
                 "stress": ch.get("stress", 0),
                 "outlook": ch.get("outlook", 50),
                 "temp_traits": ch.get("temp_traits", "[]")},
                today.toordinal() * 1440 if today else 0)
                if (_m_sf is not None and hasattr(_m_sf, "mood_for")) else None)
        else:
            line["mood"] = None
        beside.append(line)
    if player_age is None and player_id in b.chars:
        player_age = years_between((b.chars.get(player_id) or {}).get("dob"), today)
    _lord_es_d = _esteem_rec(b, player_id)
    _lord_kin = player_id in blood_kin_ids
    _lord_ori_ok = feel_words.orientation_matches(my_sexuality, my_sex, player_gender or "")
    _lord_nuanced = _lord_kin or (not _lord_ori_ok)
    _lord_cue = (feel_words.conflicted_pull_cue(immediate_kin=_lord_kin, orientation_mismatch=not _lord_ori_ok)
                 if (_lord_nuanced and int(attraction_to_player or 0) >= 60) else None)
    if player_beside:
        beside.append(_lord_line(player_id, player_name, True,
                                 player_audience, opinion_of_player,
                                 fear_of_player, player_grudge, lord_ties,
                                 attraction_to_player, esteem=_lord_es_d,
                                 player_gender=player_gender,
                                 player_title=player_title,
                                 player_age=player_age,
                                 nuanced_attraction=_lord_nuanced,
                                 conflicted_pull_cue=_lord_cue))

    # ELSEWHERE: `else_order` (elsewhere_order) minus the dead, capped.
    order = [c for c in else_order
             if not (b.chars.get(c["cid"]) or {}).get("dead")]
    more_else = max(0, len(order) - elsewhere_cap)
    elsewhere = []
    for c in order[:elsewhere_cap]:
        cid = c["cid"]
        ch = b.chars.get(cid) or {}
        in_keep = bool(cid in roster_by_cid and locations.get(cid)
                       and cid not in riders and cid not in away_cids)
        m = roster_by_cid.get(cid)
        tier = 2 if (cid in kin_tie or cid in friend_ids
                     or lover_id == cid) else 1
        line = base_line(cid, c.get("name") or ch.get("name"),
                         c.get("name") or ch.get("name"), False, tier, False,
                         years_between(ch.get("dob"), today))
        line["in_keep"] = in_keep
        line["seekable"] = bool(in_keep and m and not asleep_of(m))
        elsewhere.append(line)
    if not player_beside:
        elsewhere.append(_lord_line(player_id, player_name, False,
                                    player_audience, opinion_of_player,
                                    fear_of_player, player_grudge, lord_ties,
                                    attraction_to_player, esteem=_lord_es_d,
                                    player_gender=player_gender,
                                    player_title=player_title,
                                    player_age=player_age,
                                    nuanced_attraction=_lord_nuanced,
                                    conflicted_pull_cue=_lord_cue))
    return {"beside": beside, "elsewhere": elsewhere,
            "more_beside": 0, "more_elsewhere": more_else}  # caller sets more_beside


def _lord_line(player_id, player_name, beside, audience, opinion, fear,
               grudge, kin_ties=(), attraction=0, esteem=None,
               player_gender=None, player_title=None, player_age=None,
               nuanced_attraction=False, conflicted_pull_cue=None):
    """The ruler: always known by name, opinion AND fear always worded.
    `kin_ties` are the bonds held with HER (kin, spouse, betrothed, lover)."""
    fem = str(player_gender or "").strip().lower().startswith("f")
    pt = str(player_title or "").strip()
    station = (f"the {pt}" if (fem and pt) else ("the lady" if fem else "the lord"))
    ties = [{"kind": "lord", "word": "your lady" if fem else "your lord"}] + list(kin_ties or ())
    if grudge:
        ties.append({"kind": "grudge", "word": "grudge"})
    out = {"cid": player_id, "name": player_name, "shown": player_name,
           "stranger": False, "is_lord": True, "station": station,
           "age": player_age,
           "sex": player_gender or None, "player_title": pt or None,
           "rank_rel": "outranks you", "ties": ties,
           "feel": feel_words.words_of(opinion, 0, fear, attraction,
                                       always=("opinion", "fear"),
                                       nuanced_attraction=nuanced_attraction),
           "esteem": esteem,
           "beside_you": bool(beside),
           "holding_an_audience": bool(audience),
           "known": []}
    if conflicted_pull_cue:
        out["conflicted_pull_cue"] = conflicted_pull_cue
    return out


def away_far_lines(b, *, me, kin_all, spouse, friends, lover, grudge, away,
                   far, far_roles, roster_by_cid):
    """(away_lines, far_lines): the existing `away` / `people_afar` entries
    plus the station and the tie of each. Station is the roles' word (None
    when they name only a bracket); tie is the first of kin / spouse / lover /
    friend / grudge that holds, as {"kind","word"} or None."""
    kin_tie = {k["cid"]: k["tie"] for k in kin_all}
    friend_ids = {f["cid"] for f in (friends or ())}

    def tie_of(cid):
        if cid in kin_tie:
            return {"kind": "kin", "word": kin_tie[cid]}
        if spouse and spouse.get("cid") == cid:
            if spouse.get("promised"):      # the minor fence
                return {"kind": "promised",
                        "word": "promised in marriage by the houses"}
            w = "betrothed" if spouse.get("betrothed") else "spouse"
            return {"kind": w, "word": w}
        if lover and lover.get("cid") == cid:
            return {"kind": "lover", "word": "lover"}
        if cid in friend_ids:
            return {"kind": "friend", "word": "friend"}
        if grudge and grudge.get("cid") == cid:
            return {"kind": "grudge", "word": "grudge",
                    "over": grudge_over_words(grudge.get("over"))}
        return None

    def station_of(cid, roles=None):
        ch = b.chars.get(cid) or {}
        return station_word(roles or ch.get("roles")
                            or (roster_by_cid.get(cid) or {}).get("roles"))

    away_lines = []
    for a in away or ():
        d = dict(a)
        d["station"] = station_of(a.get("cid"))
        d["tie"] = tie_of(a.get("cid"))
        away_lines.append(d)
    far_lines = []
    for f in far or ():
        d = dict(f)
        d["station"] = station_of(f.get("cid"), (far_roles or {}).get(f.get("cid")))
        d["tie"] = tie_of(f.get("cid"))
        far_lines.append(d)
    return away_lines, far_lines


# ---------------------------------------------------------------------------
# Succession, claims, and known active plots (Epic C phase C1)
# ---------------------------------------------------------------------------

def heir_lines_of(conn, cid: str) -> list[dict]:
    """Batched succession facts for `cid` across all TitleNodes where `cid` has
    an `HEIR_TO` edge. Returns JSON-clean dicts (no prose), with every other
    soul's name resolved via `deeds.viewer_namer(conn, cid)`."""
    cid_s = str(cid or "")
    if not cid_s:
        return []
    my_rows = _rows(
        conn,
        "MATCH (c:Character {id: $c})-[r:HEIR_TO]->(t:TitleNode) "
        "RETURN t.id, t.name, coalesce(t.tier, ''), r.line_of_succession "
        "ORDER BY r.line_of_succession ASC, t.id ASC",
        {"c": cid_s},
    )
    if not my_rows:
        return []

    tids = [str(r[0]) for r in my_rows if r[0]]
    if not tids:
        return []
    max_rank = max(int(r[3] or 1) for r in my_rows)

    holder_rows = _rows(
        conn,
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE t.id IN $tids "
        "RETURN t.id, h.id, h.name "
        "ORDER BY t.id ASC, h.id ASC",
        {"tids": tids},
    )
    holders: dict[str, str] = {}
    all_holders: dict[str, set[str]] = {}
    for hr in holder_rows:
        tid_h, h_cid = str(hr[0] or ""), str(hr[1] or "")
        if tid_h and h_cid:
            holders.setdefault(tid_h, h_cid)
            all_holders.setdefault(tid_h, set()).add(h_cid)

    ahead_by_tid: dict[str, list[tuple[int, str]]] = {}
    if max_rank > 1:
        ahead_rows = _rows(
            conn,
            "MATCH (a:Character)-[r:HEIR_TO]->(t:TitleNode) "
            "WHERE t.id IN $tids AND r.line_of_succession < $max_rank "
            "RETURN t.id, r.line_of_succession, a.id, a.name "
            "ORDER BY t.id ASC, r.line_of_succession ASC, a.id ASC",
            {"tids": tids, "max_rank": int(max_rank)},
        )
        for ar in ahead_rows:
            tid_a = str(ar[0] or "")
            a_rank = int(ar[1] or 0)
            a_cid = str(ar[2] or "")
            if tid_a and a_cid and a_rank >= 1:
                ahead_by_tid.setdefault(tid_a, []).append((a_rank, a_cid))

    from db import deeds as _deeds
    namer = _deeds.viewer_namer(conn, cid_s)
    need_cids = [hc for hc in holders.values() if hc]
    for alist in ahead_by_tid.values():
        for _ar, ac in alist:
            if ac:
                need_cids.append(ac)
    if need_cids:
        namer.prefetch(need_cids)

    out: list[dict] = []
    for r in my_rows:
        tid = str(r[0] or "")
        if not tid or cid_s in all_holders.get(tid, ()):
            continue
        tname = str(r[1] or "")
        trank = str(r[2] or "")
        rank_int = int(r[3] or 1)
        h_cid = holders.get(tid, "")
        ahead_list = [
            {"place": int(a_rank), "cid": a_cid, "shown": namer(a_cid)}
            for a_rank, a_cid in ahead_by_tid.get(tid, ())
            if int(a_rank) < rank_int and a_cid != cid_s
        ]
        out.append({
            "title_id": tid,
            "title_name": tname,
            "title_rank": trank,
            "place": rank_int,
            "holder_cid": h_cid,
            "holder_shown": namer(h_cid) if h_cid else "",
            "ahead": ahead_list,
        })
    return out


def claim_lines_of(conn, cid: str, day_ord: int) -> list[dict]:
    """Batched active claim facts for `cid` across unheld TitleNodes where
    `cid` holds an unexpired `CLAIM_ON` edge. Returns `[]` if `CLAIM_ON` is
    absent on a raw DB."""
    cid_s = str(cid or "")
    if not cid_s:
        return []
    try:
        d_ord = int(day_ord or 0)
        cl_rows = _rows(
            conn,
            "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode) "
            "WHERE coalesce(cl.expires_day, 0) = 0 OR cl.expires_day >= $day_ord "
            "RETURN t.id, t.name, coalesce(t.tier, ''), "
            "coalesce(cl.kind, 'succession'), coalesce(cl.since_day, 0), "
            "coalesce(cl.expires_day, 0) "
            "ORDER BY t.id ASC",
            {"c": cid_s, "day_ord": d_ord},
        )
        if not cl_rows:
            return []

        tids = sorted({str(r[0]) for r in cl_rows if r[0]})
        if not tids:
            return []

        holder_rows = _rows(
            conn,
            "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE t.id IN $tids "
            "RETURN t.id, h.id, h.name "
            "ORDER BY t.id ASC, h.id ASC",
            {"tids": tids},
        )
        holders: dict[str, str] = {}
        all_holders: dict[str, set[str]] = {}
        for hr in holder_rows:
            tid_h, h_cid = str(hr[0] or ""), str(hr[1] or "")
            if tid_h and h_cid:
                holders.setdefault(tid_h, h_cid)
                all_holders.setdefault(tid_h, set()).add(h_cid)

        # Keep only unheld titles, deduplicating multiple active edges per title
        # (preferring permanent expires_day == 0, else the latest expires_day).
        best_by_tid: dict[str, tuple] = {}
        order_tids: list[str] = []
        for r in cl_rows:
            tid = str(r[0] or "")
            if not tid or cid_s in all_holders.get(tid, ()):
                continue
            exp_day = int(r[5] or 0)
            prev = best_by_tid.get(tid)
            if prev is None:
                order_tids.append(tid)
                best_by_tid[tid] = r
            else:
                prev_exp = int(prev[5] or 0)
                if prev_exp > 0 and (exp_day == 0 or exp_day > prev_exp):
                    best_by_tid[tid] = r

        if not order_tids:
            return []

        from db import deeds as _deeds
        namer = _deeds.viewer_namer(conn, cid_s)
        need_cids = [holders[tid] for tid in order_tids if holders.get(tid)]
        if need_cids:
            namer.prefetch(need_cids)

        out: list[dict] = []
        for tid in order_tids:
            r = best_by_tid[tid]
            tname = str(r[1] or "")
            trank = str(r[2] or "")
            cl_kind = str(r[3] or "succession")
            exp_day = int(r[5] or 0)
            h_cid = holders.get(tid, "")
            out.append({
                "title_id": tid,
                "title_name": tname,
                "title_rank": trank,
                "kind": cl_kind,
                "holder_cid": h_cid,
                "holder_shown": namer(h_cid) if h_cid else "",
                "expires_days": (exp_day - d_ord) if exp_day > 0 else None,
            })
        return out
    except Exception:
        return []


def known_plots_of(conn, cid: str) -> list[dict]:
    """Active plots `cid` knows of through `KNOWS_DEED` (excluding plots led by
    `cid`, which render in `YOUR SCHEME`), capped to 4 and formatted via
    `deeds.viewer_namer(conn, cid)`."""
    cid_s = str(cid or "")
    if not cid_s:
        return []
    from db import plots as _plots
    # A plot this soul LEADS shows here too when it is a modern (plt_ / c4) plot, so a C4 leader
    # sees "You are plotting against..." on handoff. Never a C2 plot (it renders under YOUR PLOT)
    # and never a legacy th_/thw_ led thread (it renders under YOUR SCHEME). Same one query.
    def _show(p):
        if str(p.get("leader_id") or "") != cid_s:
            return True
        det = p.get("detail_obj") or {}
        if det.get("c2_plot"):
            return False
        return bool(det.get("c4_plot")) or str(p.get("id") or "").startswith("plt_")

    rows = [
        p for p in (_plots.plots_known_by(
            conn, cid_s, active_only=True, include_led=True
        ) or []) if _show(p)
    ][:4]
    if not rows:
        return []

    from db import deeds as _deeds
    namer = _deeds.viewer_namer(conn, cid_s)
    need_cids: list[str] = []
    for p in rows:
        l_cid = str(p.get("leader_id") or "")
        t_cid = str(p.get("target_id") or "")
        if l_cid:
            need_cids.append(l_cid)
        if t_cid and t_cid != cid_s:
            need_cids.append(t_cid)
    if need_cids:
        namer.prefetch(need_cids)

    out: list[dict] = []
    for p in rows:
        l_cid = str(p.get("leader_id") or "")
        t_cid = str(p.get("target_id") or "")
        is_self = (t_cid == cid_s)
        leader_shown = namer(l_cid) if l_cid else ""
        target_shown = "you" if is_self else (namer(t_cid) if t_cid else "")
        out.append({
            "plot_id": str(p.get("id") or ""),
            "kind": str(p.get("kind") or ""),
            "aim": str(p.get("aim") or ""),
            "state": str(p.get("state") or ""),
            "leader_cid": l_cid,
            "leader_shown": leader_shown,
            "target_cid": t_cid,
            "target_shown": target_shown,
            "target_is_self": bool(is_self),
            "my_role": str(p.get("my_role") or ""),
            "my_job": str(p.get("my_job") or ""),
            "stance": str(p.get("stance") or "neutral"),
            "raw_stance": str(p.get("raw_stance") or ""),
            "would_be_supporter": bool(p.get("would_be_supporter")),
        })
    return out


def format_your_plot(conn, cid: str, raw_plot: dict | None,
                     raw_targets: dict | None = None) -> tuple[dict | None, dict]:
    """The plot this soul stands in and the people it may name, as the soul
    perceives them (`plot_keep.plot_offers_for`'s raw view in, JSON-clean
    words out; never a raw number). Names go through `deeds.viewer_namer` in
    ONE prefetch; the lord is "the lord". Called from
    `idle_engine._snapshot_context`, NOT from `_snapshot_v2`, so the warm
    query budget of the snapshot does not move."""
    cid_s = str(cid or "")
    raw_targets = raw_targets if isinstance(raw_targets, dict) else {}
    if not cid_s or conn is None or (not raw_plot and not any(raw_targets.values())):
        return None, {}
    from db import deeds as _deeds
    namer = _deeds.viewer_namer(conn, cid_s)
    need: list[str] = []
    if raw_plot:
        need += [str(raw_plot.get("leader_id") or ""), str(raw_plot.get("target_id") or "")]
        need += [str(r.get("cid") or "") for r in raw_plot.get("recruits") or ()]
    for rows in raw_targets.values():
        need += [str(t.get("cid") or "") for t in rows or () if not t.get("is_player")]
    need = [c for c in need if c]
    if need:
        namer.prefetch(need)

    your_plot = None
    if raw_plot:
        l_cid, t_cid = str(raw_plot.get("leader_id") or ""), str(raw_plot.get("target_id") or "")
        tdos = None
        if t_cid:
            try:
                trow = _rows(conn, "MATCH (c:Character {id: $t}) RETURN c.roles, coalesce(c.is_noble, false), coalesce(c.home_id, ''), coalesce(c.gender, '')", {"t": t_cid})
                if trow:
                    tr, tn, th, tg = trow[0]
                    role_w = ("the lady" if str(tg).lower().startswith("f") else "the lord") if "Player" in (tr or ()) else (station_word(tr) or ("noble" if tn else "of the household"))
                    from db import household_roles as _hr_fp
                    hid = str(th or "") or str(_hr_fp.fort_of(conn, t_cid) or "")
                    hr_n = _rows(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": hid}) if hid else []
                    home_w = re.sub(r"\s*#\d+\b", "", str(hr_n[0][0] or "") if hr_n else "").strip()
                    op_r = _rows(conn, "MATCH (:Character {id: $a})-[r:OPINION_OF]->(:Character {id: $b}) RETURN coalesce(r.score, 0) ORDER BY r.score DESC LIMIT 1", {"a": cid_s, "b": t_cid})
                    tdos = {"role": role_w, "home": home_w, "opinion": feel_words.word("opinion", int(op_r[0][0] or 0) if op_r else 0)}
            except Exception:
                tdos = None
        your_plot = {
            "plot_id": str(raw_plot.get("plot_id") or ""),
            "my_role": str(raw_plot.get("my_role") or ""),
            "my_job": str(raw_plot.get("my_job") or ""),
            "kind": str(raw_plot.get("kind") or ""),
            "aim": str(raw_plot.get("aim") or ""),
            "state": str(raw_plot.get("state") or ""),
            "leader_shown": namer(l_cid) if l_cid else "",
            "target_shown": namer(t_cid) if t_cid else "",
            "target_dossier": tdos,
            "recruits": [{"shown": namer(str(r["cid"])), "job": str(r.get("job") or "")}
                         for r in raw_plot.get("recruits") or () if r.get("cid")],
            "supporter_count_word": str(raw_plot.get("supporter_count_word") or ""),
            "ripeness_word": str(raw_plot.get("ripeness_word") or ""),
            "is_ripe": bool(raw_plot.get("is_ripe")),
            "missing_need": str(raw_plot.get("missing_need") or ""),
            "odds_word": str(raw_plot.get("odds_word") or ""),
            "risk_word": str(raw_plot.get("risk_word") or ""),
            "can_strike": bool(raw_plot.get("can_strike")),
            "strike_mode": str(raw_plot.get("strike_mode") or ""),
        }
    targets: dict[str, list[dict]] = {}
    for key, rows in raw_targets.items():
        targets[key] = [
            {**t, "shown": "the lord" if t.get("is_player") else namer(str(t.get("cid") or ""))}
            for t in rows or ()
        ]
    return your_plot, targets

