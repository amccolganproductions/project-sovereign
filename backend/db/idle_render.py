"""The idle decision's USER MESSAGE — who this soul is and this hour, as headed
prose (idle prompt v2, 2026-10-06; plan: plans/idle_prompt_v2.md, section C).

Pure: it reads the snapshot ctx `idle_engine._snapshot_context` gathered and
returns text. No database, no clock, no LLM — `_decide_llm` runs on a slot
with no database access, so everything here was gathered before.

THE LAWS OF THIS FILE
  * Every string here is PROMPT TEXT: it is read by the decide model. Second
    person, plain, and NEVER an example line (the model parrots samples).
  * The HEADINGS are named by the static rules (IDLE_STATIC_RULES) and the
    schema; change one and change it there too.
  * A section with nothing in it is omitted — except the ones the rules reason
    from, which always print a plain negative: THE MOMENT, WHERE YOU STAND,
    THE PEOPLE BESIDE YOU, YOUR SCHEME.
  * Feelings in WORDS, never numbers (db/feel_words, shared with the dialogue,
    so a soul reads the same in both prompts).
  * Per-soul choices (feed, the physician, drink, the adult choices, the
    schemes) and the adult licence ride HERE, at the end — never in the cached
    static prefix, which must stay byte-identical for every soul.
"""
import re

from db.ages import ADULT_AGE, CHILD_AGE, ROMANCE_MIN

# A per-soul choice that is not built yet stays out of the prompt until its
# executor exists (offering a choice the engine demotes to brood is a lie).
# `flirt`'s executor was built 2026-10-06 (idle_engine._execute), so it is on;
# the switch stays as the one place to take the choice off the menu.
FLIRT_READY = True

H_MOMENT = "THE MOMENT"
H_WHERE = "WHERE YOU STAND"
H_WHO = "WHO YOU ARE"
H_BODY = "YOUR BODY AND HEART"
H_BESIDE = "THE PEOPLE BESIDE YOU"
H_TALK = "TALK IN THE ROOM"
H_ELSEWHERE = "ELSEWHERE WITHIN REACH"
H_AWAY_FAR = "AWAY AND FAR"
H_SCHEME = "YOUR SCHEME"
H_PLOT = "YOUR PLOT"
H_NOTE = "YOUR NOTE"
H_COUNCIL = "THE COUNCIL YOU JUST SAT AT"
H_LAST_TALK = "YOUR LAST TALK"
H_LETTER = "A LETTER IN YOUR HAND"
H_REMEMBER = "WHAT YOU REMEMBER"
H_KNOW = "WHAT YOU KNOW OF OTHERS"
H_FEET = "WHERE YOUR FEET CAN TAKE YOU"


def _s(x):
    return str(x or "").strip()


def _join(items, last="and"):
    items = [_s(i) for i in items if _s(i)]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + f" {last} " + items[-1]


def _the(place):
    """A place with its article, never 'the The Council Hall'."""
    p = _s(place)
    if not p:
        return ""
    return p if p.lower().startswith("the ") else f"the {p}"


def _lower_first(t):
    t = _s(t)
    return t[:1].lower() + t[1:] if t else ""


# DESIRE IS ALWAYS SHOWN, every band, kin or not (user, 2026-10-06: "so the
# NPC knows exactly where they stand"), as the dialogue does for those present.
# The gatherer marks a neutral axis None; for a known soul that reads
# "neutral". A stranger's feelings are unknown, not neutral, and stay unsaid.
_FEAR_WORDS = ("intimidated", "terrified")


def _faith_words(faith_id, group=None):
    """The faith's own words (religion_catalog.moral_words, shared with the
    dialogue's faith block); Christian words when nothing can be told."""
    try:
        from db import religion_catalog as _rc
        return _rc.moral_words(_s(faith_id), group)
    except Exception:
        return {"wrongs": "Its sins", "allowed": "Not sins in it",
                "virtues": "Its virtues"}


def _strain(stress):
    s = int(stress or 0)
    if s >= 90:
        return "You are at the very edge of yourself."
    if s >= 70:
        return "You are fraying, and it shows."
    if s >= 45:
        return "You are stretched thin."
    return ""


def _hour_word(h):
    """An hour of the day in the words of the house."""
    try:
        h = int(h)
    except Exception:
        return ""
    names = {0: "midnight", 12: "noon"}
    if h in names:
        return names[h]
    return f"{h % 12} in the {'morning' if h < 12 else 'afternoon' if h < 18 else 'evening'}"


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

def _moment(ctx):
    lines = []
    clock = ctx.get("clock") or {}
    when = _s(clock.get("hhmm"))
    phase = _s(clock.get("phase"))
    date = _s(ctx.get("world_date"))
    head = ", ".join(x for x in (when, phase) if x)
    lines.append(f"It is {head}, {date}." if head and date
                 else f"It is {date}." if date else "")
    sd = ctx.get("special_day")
    for n in ([sd] if isinstance(sd, str) else (sd or [])):
        n = _s(n)
        if n:
            lines.append(n[0].upper() + n[1:].rstrip(".") + ".")
    meal = ctx.get("next_meal") or {}
    if meal.get("meal") or meal.get("name"):
        what = _s(meal.get("meal") or meal.get("name"))
        where = f" in {_the(meal.get('room_name'))}" if meal.get("room_name") else ""
        if meal.get("now"):
            lines.append(f"{what[0].upper() + what[1:]} is being served now{where}.")
        else:
            day = " tomorrow" if meal.get("tomorrow") else ""
            lines.append(f"The next meal is {what}{day}, at "
                         f"{_hour_word(meal.get('hour'))}{where}.")
    if _s(ctx.get("current_thread_text")):
        if ctx.get("duty_binds"):
            end = (f"Your shift ends at {_hour_word(ctx['shift_end_hour'])}. "
                   if ctx.get("shift_end_hour") is not None else "")
            lines.append(f"{end}Your post binds you: leaving it mid-shift is noticed.")
    elif _s(ctx.get("duty")):
        bind = (" Your post binds you: leaving it mid-shift is noticed."
                if ctx.get("duty_binds") else "")
        end = (f" Your shift ends at {_hour_word(ctx['shift_end_hour'])}."
               if ctx.get("shift_end_hour") is not None else "")
        lines.append(f"Your duty this hour: {_lower_first(ctx['duty'])}.{end}{bind}")
    cu = ctx.get("council_upcoming") or {}
    if cu.get("hour") is not None:
        room = f" in {_the(cu.get('room_name'))}" if cu.get("room_name") else ""
        # (seekers-loading B1, bugs 20261202-215319/-215456) told by audience:
        # a bare "the matter before it" sent four souls to find the lord about
        # the same mill an hour before the sitting. A seat holder speaks to it
        # at the table; a soul without one hears the house's news, not an
        # errand; and once he has been told, everyone knows he knows.
        line = f"The lord's council sits at {_hour_word(cu['hour'])}{room}."
        if cu.get("in_congregation"):
            line += " You have a seat at it."
        if _s(cu.get("matter")):
            line += f" The matter before it: {_s(cu['matter']).rstrip('.')}."
        if cu.get("in_congregation"):
            line += ((" What you have to say of it, you say there, at the "
                      "table, before the lord and the council.")
                     if _s(cu.get("matter")) else
                     (" What you have to say, you say there, at the table, "
                      "before the lord and the council."))
        else:
            # (Carbon review) never "no part in carrying it to the lord": the
            # Page who bears the summons of the sitting carries exactly that.
            line += (" It is the council's business; you have no seat at it, "
                     "and its matter is not yours to bring before the lord.")
        if cu.get("lord_knows"):
            line += " The lord has been told of the sitting."
        lines.append(line)
    ch = ctx.get("council_held") or {}
    if _s(ch.get("when")):
        room = f" in {_the(ch.get('room_name'))}" if ch.get("room_name") else ""
        line = f"The lord's council sat {_s(ch['when'])}{room} and has risen."
        if ch.get("in_absentia"):
            line += " The lord never came; it sat without him."
        elif ch.get("left_early"):
            line += " The lord left before it rose."
        if _s(ch.get("account")):
            line += f" {_s(ch['account'])}"
        lines.append(line)
    # The knock nobody answered: a per-turn fact, so it rides the volatile
    # MOMENT block, never the cached static rules.
    door = ctx.get("door_offer") or {}
    if door.get("choices") and door.get("room_name") and door.get("overhear"):
        # A sitting's closed hall, offered with no knock (council-absent D6).
        lines.append(f"The council is sitting behind the closed door of "
                     f"{_the(door['room_name'])}.")
    elif door.get("choices") and door.get("room_name"):
        lines.append(f"You knocked at the door of {_the(door['room_name'])} a "
                     f"little while ago, seeking "
                     f"{door.get('target_name') or 'someone'}, and nobody "
                     f"answered.")
    return [l for l in lines if l]


def _where(ctx):
    room = _s(ctx.get("room_name")) or "somewhere you cannot name"
    keep = _s(ctx.get("keep_name"))
    if ctx.get("is_outdoor"):
        place = _s(ctx.get("outdoor_place"))
        if place:
            bits = [f"Outdoors in {room} ({place})"]
        else:
            bits = [f"Outdoors in {room}" + (f", at {keep}" if keep and keep != room else "")]
    else:
        bits = [f"{room}" + (f", in {keep}" if keep and keep != room else "")]
        owner = ctx.get("room_owner") or {}
        if owner.get("own"):
            bits.append("your own room")
        elif owner.get("owners"):
            bits.append(f"the room of {_join(owner['owners'])}")
        elif ctx.get("room_public"):
            bits.append("a public room")
    lines = [", ".join(bits) + "."]
    light = _s(ctx.get("light_line"))
    level = _s(ctx.get("light_level"))
    if light:
        lines.append(light)
    elif level:
        lines.append(f"The light here: {level}.")
    if _s(ctx.get("posture")):
        lines.append(f"You are {_s(ctx['posture'])}.")
    ail = [a for a in (ctx.get("ailments") or []) if _s(a)]
    if ail:
        lines.append(f"You are {_join([a.lower() for a in ail])}.")
    if ctx.get("held"):
        lines.append("You are held where you are, and cannot leave.")
    if _s(ctx.get("captivity_line")):
        lines.append(_s(ctx["captivity_line"]))
    return lines


def _orientation_line(sexuality, sex):
    """PROMPT TEXT (Opus, bf1107b). One plain line: whom desire draws this soul
    toward. '' when the sheet holds no orientation."""
    s = (sexuality or "").strip().lower()
    woman = sex.startswith("f")
    man = sex.startswith("m")
    if s == "heterosexual" and (woman or man):
        return f"Desire, when it stirs in you, draws you to {'men' if woman else 'women'} only."
    if s == "homosexual" and (woman or man):
        return f"Desire, when it stirs in you, draws you to {'women' if woman else 'men'} only."
    if s == "bisexual":
        return "Desire, when it stirs in you, may draw you to men and women alike."
    if s == "asexual":
        return "You feel no carnal desire for anyone."
    return ""


def _who(ctx):
    lines = []
    sex = _s(ctx.get("sex")).lower()
    age = ctx.get("age")
    first = _s(ctx.get("name"))
    if age is not None:
        first += f", {age}"
    if sex:
        first += f", a {'woman' if sex.startswith('f') else 'man' if sex.startswith('m') else sex}"
    station = _s(ctx.get("role"))
    if station.lower() == "family":
        station = "of the lord's family"
    rank = _s(ctx.get("rank_word"))
    if station or rank:
        first += "; " + " — ".join(x for x in (station, rank) if x)
    lines.append(first + ".")
    # YOUR ORIENTATION (Opus, bf1107b, user 11-07): two heterosexual men
    # sought each other because nothing in this prompt said who draws them.
    # Never for a child (the minor fence: desire is not a child's to weigh).
    try:
        from db import ages as _ages_o
        _minor = _ages_o.is_romance_minor(age)
    except Exception:
        _minor = True
    _ori = "" if _minor else _orientation_line(_s(ctx.get("sexuality")), sex)
    if _ori:
        lines.append(_ori)
    # YOUR PURSE (Opus, bf1107d, user 11-07): the coin she carries, plainly.
    if ctx.get("purse") is not None:
        try:
            from db import finance_model as _fm_w
            _pp = int(ctx["purse"])
            lines.append(f"Your purse holds {_fm_w.fmt_lsd(_pp)} ({_pp} pence)." if _pp > 0
                         else "Your purse is empty.")
        except Exception:
            pass
    for h in ctx.get("heir_lines") or ():
        hl = _heir_line(h)
        if hl:
            lines.append(hl)
    for cl in ctx.get("claim_lines") or ():
        cll = _claim_line(cl)
        if cll:
            lines.append(cll)
    play = ctx.get("trait_play")
    if isinstance(play, (list, tuple)) and play:
        tl = []
        for p in play:
            if isinstance(p, dict):
                t, line = _s(p.get("trait")), _s(p.get("line"))
                if not t:
                    continue
                tag = (" (hidden: you know it of yourself, and others do not)"
                       if p.get("hidden") else "")
                tl.append(f"- {t}{tag}" + (f": {line}" if line else ""))
            elif _s(p):
                tl.append(f"- {_s(p)}")
        if tl:
            lines.append("Your traits, and what they make you do:\n" + "\n".join(tl))
    elif ctx.get("trait_names") or ctx.get("traits"):
        lines.append("Your traits: "
                     + _join(ctx.get("trait_names") or ctx["traits"]) + ".")
    if _s(ctx.get("personality")):
        lines.append("Your nature: " + _s(ctx["personality"]))
    vals = [_s(v).lower() for v in (ctx.get("values") or []) if _s(v)]
    if vals:
        lines.append(f"You admire those who are {_join(vals)}: you warm to "
                     f"those who are, and cool toward those who are not.")
    short = [_s(v).lower() for v in (ctx.get("shortfalls") or []) if _s(v)]
    if short:
        lines.append(f"You would be {_join(short)} yourself, and you fall "
                     f"short of it, and that shames you.")
    # THE FAITH comes from faith_moral, read off the soul's own faith edge.
    # The older public_faith / secret_faith keys read a soul sheet that never
    # loads (load_soul was handed a cid), so every soul read as Catholic.
    fm = ctx.get("faith_moral") or {}
    faith = _s(fm.get("name")) or _s(ctx.get("public_faith"))
    if faith:
        w = _faith_words(fm.get("id"), fm.get("group"))
        fl = f"Your faith, openly: {faith}."
        if fm.get("sins"):
            fl += f" {w['wrongs']}: {_join(fm['sins']).rstrip('.')}."
        if _s(fm.get("not_sins")):
            import re as _re
            # The list, without the catalog's closing gloss ("... are natural
            # and honourable — no shame in them"): the heading already says it.
            ns = _re.sub(r",?\s+(are|is)\s+natural\b.*$", "",
                         _s(fm["not_sins"]), flags=_re.I).rstrip(" .—-")
            if ns:
                fl += f" {w['allowed']}: {ns}."
        if fm.get("virtues"):
            fl += f" {w['virtues']}: {_join(fm['virtues']).rstrip('.')}."
        lines.append(fl)
    if _s(fm.get("secret_name")):
        lines.append(f"In secret you follow {_s(fm['secret_name'])}, and "
                     f"nobody must know it.")
    if ctx.get("goals"):
        lines.append("Your goals: " + "; ".join(_s(g) for g in ctx["goals"] if _s(g)) + ".")
    purposes = ctx.get("purposes_rendered")
    if purposes:
        lines.append("\n".join(_s(p) for p in purposes if _s(p)))
    if ctx.get("likes"):
        lines.append("Small things you love: " + _join(ctx["likes"]) + ".")
    if ctx.get("dislikes"):
        lines.append("Small things you cannot abide: " + _join(ctx["dislikes"]) + ".")
    if _s(ctx.get("wound")):
        lines.append("The old hurt that shaped you: " + _s(ctx["wound"]))
    if _s(ctx.get("never_would")):
        lines.append("The thing you would never do: " + _s(ctx["never_would"]))
    if _s(ctx.get("secret")):
        lines.append("Your secret, which you keep: " + _s(ctx["secret"]))
    return lines


def _body(ctx):
    lines = []
    thread_txt = _s(ctx.get("current_thread_text"))
    if thread_txt:
        lines.append(thread_txt)
    else:
        st = _strain(ctx.get("stress"))
        if st:
            lines.append(st)
    mood = _s(ctx.get("current_mood"))
    if mood and mood.lower() != "steady":
        lines.append(f"Your mood: {mood}.")
    for w in ctx.get("wants") or []:
        if _s(w):
            lines.append(_s(w))
    return lines


def _feel_phrase(feel, lord=False, stranger=False):
    """Your own feelings toward someone, in words. Opinion always; trust,
    fear and attraction when they say something (the gatherer marks a neutral
    axis None); for the lord, fear always."""
    feel = feel or {}
    out = []
    if _s(feel.get("opinion")):
        out.append(f"your regard: {_s(feel['opinion'])}")
    if _s(feel.get("trust")):
        out.append(f"trust: {_s(feel['trust'])}")
    if _s(feel.get("fear")) or lord:
        out.append(f"fear: {_s(feel.get('fear')) or 'none to speak of'}")
    if not stranger:
        out.append(f"desire: {_s(feel.get('attraction')) or 'neutral'}")
    return "; ".join(out)


def _sex_word(sex):
    s = _s(sex).lower()
    return "a woman" if s.startswith("f") else "a man" if s.startswith("m") else ""


def _tie_words(ties):
    out = []
    for t in ties or []:
        if isinstance(t, dict):
            w = _s(t.get("word"))
            kind = _s(t.get("kind"))
            # A bond is YOURS: "your son", "your friend" - never a bare word
            # that could be read as what they are to someone else. A grudge
            # and a desire are not titles, so they are said as what they are.
            if kind == "grudge":
                w = "you hold a grudge against them"
            elif kind == "flame":
                w = "you are drawn to them"
            elif kind == "promised":
                # A promise between the houses where a child is party (the
                # minor fence): never "your ...", it is not a bond of theirs.
                w = w or "promised in marriage by the houses"
            elif w and not w.lower().startswith(("your ", "you ")):
                w = "your " + w
            if w and _s(t.get("over")):
                w += f" (over {_s(t['over'])})"
            if w:
                out.append(w)
        elif _s(t):
            out.append(_s(t))
    return out


def _regard_phrase(r):
    """Their regard of you, read from their bearing — approximate words."""
    if not r:
        return ""
    if isinstance(r, str):
        return r
    # An axis that has never formed is None (feel_words: no feeling, no
    # read) - said as nothing to read, never guessed.
    bits = []
    if _s(r.get("opinion")):
        bits.append(_s(r["opinion"]))
    if _s(r.get("fear")) in _FEAR_WORDS:
        bits.append(f"{_s(r['fear'])} by you")
    if _s(r.get("attraction")):
        bits.append(f"their desire for you: {_s(r['attraction'])}")
    return ", ".join(bits) or "nothing you can read in them yet"


def _person(p, beside):
    """One person, as this soul knows them (the PERSON LINE, plan section C)."""
    name = _s(p.get("shown") or p.get("name")) or "someone"
    head = [name]
    who = ", ".join(x for x in (_s(p.get("age_word")), _sex_word(p.get("sex"))) if x)
    if who:
        head.append(who)
    parts = [" — ".join([head[0], ", ".join(head[1:])]) if len(head) > 1 else head[0]]
    station = _s(p.get("station"))
    rank = _s(p.get("rank_rel"))
    if station or rank:
        parts.append(" — ".join(x for x in (station, rank) if x))
    if p.get("commandable"):
        parts.append("yours to command")
    ties = _tie_words([t for t in (p.get("ties") or [])
                       if not (p.get("is_lord") and isinstance(t, dict)
                               and t.get("kind") == "lord")])
    if ties:
        parts.append(_join(ties))
    if p.get("married_to"):
        parts.append(f"married to {_join(p['married_to'])}")
    feel = _feel_phrase(p.get("feel"), lord=bool(p.get("is_lord")),
                        stranger=bool(p.get("stranger")))
    if feel:
        parts.append(feel)
    line = "- " + "; ".join(parts) + "."
    extra = []
    rg = _regard_phrase(p.get("their_regard"))
    if rg:
        sure = (" (you know them well)" if int((p.get("their_regard") or {}).get("tier") or 0) >= 2
                else " (you hardly know them)")
        extra.append(f"Your read of them toward you, which may be wrong{sure}: {rg}.")
    if beside:
        if p.get("asleep"):
            extra.append("Asleep.")
        elif p.get("busy"):
            extra.append("Busy in a talk of their own.")
        else:
            from db import mood_sight
            post = _s(p.get("posture"))
            ms = mood_sight.sight(p.get("mood"))
            if ms:
                post = f"{post}, {ms}" if post else ms
            now = [x for x in (post,
                               _lower_first(p.get("activity")).rstrip(".")) if x]
            if now:
                extra.append("Now: " + ", ".join(now) + ".")
        if p.get("strain"):
            extra.append("They look strained.")

    if p.get("is_lord"):
        if p.get("holding_an_audience"):
            extra.append("He is holding an audience.")
    if _s(p.get("sighted_at")) and not beside:
        # PROMPT TEXT - orchestrator owns wording. A FACT: where she last saw
        # them (a town's ELSEWHERE line; set only by idle_engine._town_ctx).
        extra.append(f"You last saw them at {_s(p['sighted_at'])}.")
    if _s(p.get("recollection")):
        extra.append(f"You recall: {_s(p['recollection'])}")
    for k in p.get("known") or []:
        if _s(k):
            extra.append(f"You know: {_s(k)}")
    if extra:
        line += " " + " ".join(extra)
    return line


def _beside(ctx):
    pls = ctx.get("people_lines") or {}
    pl = pls.get("beside") or []
    lines = [_person(p, True) for p in pl]
    if not lines:
        lines = ["No one is beside you."]
    if int(pls.get("more_beside") or 0):
        n = int(pls["more_beside"])
        lines.append(f"And {n} more in the room, whom you pay no mind.")
    if not ctx.get("player_co_present"):
        lines.append("The lord is not here.")
    return lines


def _talk(ctx):
    """TALK IN THE ROOM (conductor phase 4): each conversation going on beside
    this soul that she is not part of - who is talking (as HER eyes name them),
    what she has heard of it so far, and whether it is hers to join. The words
    are the orchestrator's, fixed; only the names and the heard lines are
    filled. The gatherer (idle_engine._talk_in_the_room) leaves out a soul who
    is in the talk herself, so nothing here asks. No talk, no section."""
    out = []
    for t in ctx.get("talk_in_room") or []:
        names = [_s(n) for n in (t.get("names") or []) if _s(n)]
        if not names:
            continue
        who = " and ".join(names)
        if t.get("kind") == "lord":
            lines = [f"The lord is in talk with {who}."]
        else:
            lines = [f"{who[:1].upper() + who[1:]} are talking."]
        if t.get("low"):
            lines.append("They speak too low for you to catch a word.")
        else:
            heard = [ln for ln in (t.get("lines") or [])
                     if _s(ln.get("who")) and _s(ln.get("text"))]
            if heard:
                lines.append("What you have heard so far:")
                lines.extend(f"- {_s(ln['who'])}: {_s(ln['text'])}"
                             for ln in heard)
        if t.get("private"):
            lines.append("It is a private talk; it is not yours to join.")
        out.append(("\n" if out else "") + "\n".join(lines))
    return out


def _beyond(p):
    """A person of yours who does not live in this keep: not seekable."""
    return p.get("in_keep") is False and not p.get("is_lord")


def _elsewhere(ctx):
    pl = (ctx.get("people_lines") or {}).get("elsewhere") or []
    return [_person(p, False) for p in pl if not _beyond(p)]


def _away_far(ctx):
    lines = []
    away = ctx.get("away_lines") or []
    far = ctx.get("far_lines") or []
    if away:
        lines.append("AWAY — travelling, not here:")
        for a in away:
            bits = [_s(a.get("name"))]
            if _s(a.get("station")):
                bits.append(_s(a["station"]))
            bits.extend(_tie_words([a.get("tie")]) if a.get("tie") else [])
            if _s(a.get("back_in")):
                bits.append(_s(a["back_in"]))
            lines.append("- " + "; ".join(b for b in bits if b) + ".")
    if far:
        lines.append("FAR FROM HERE — they live beyond this place; a letter reaches them:")
        for f in far:
            bits = [_s(f.get("name"))]
            if _s(f.get("station")):
                bits.append(_s(f["station"]))
            bits.extend(_tie_words([f.get("tie")]) if f.get("tie") else [])
            lines.append("- " + "; ".join(b for b in bits if b) + ".")
            if _s(f.get("thread")):
                lines.append(_s(f["thread"]))
    if _s(ctx.get("lord_letters")):
        lines.append(_s(ctx["lord_letters"]))
    beyond = [p for p in ((ctx.get("people_lines") or {}).get("elsewhere") or [])
              if _beyond(p)]
    if beyond:
        lines.append("BEYOND THIS PLACE — your people who live elsewhere, out of "
                     "your reach this hour:")
        lines.extend(_person(p, False) for p in beyond)
    if _s(ctx.get("trip_word")):
        lines.append(_s(ctx["trip_word"]))
    return lines


def _scheme(ctx):
    lines = []
    sc = ctx.get("scheme") or {}
    if sc.get("kind"):
        tgt = _s(sc.get("target"))
        kind = _s(sc.get("kind")).replace("_", " ")
        line = f"You are working a {kind}" + (f" against {tgt}" if tgt else "")
        if sc.get("days_since") is not None:
            d = int(sc["days_since"])
            line += (", begun today" if d == 0 else
                     f", begun {d} day{'s' if d != 1 else ''} ago")
        line += "."
        nb = sc.get("next_beat")
        what = _s(nb.get("what")) if isinstance(nb, dict) else _s(nb)
        if what:
            when = ""
            if isinstance(nb, dict) and nb.get("in_days") is not None:
                d = int(nb["in_days"])
                when = (" (due today)" if d <= 0 else
                        f" (due in {d} day{'s' if d != 1 else ''})")
            line += f" Its next move{when}: {what.rstrip('.')}."
        lines.append(line)
    elif not ctx.get("plot"):            # a plot of the keep speaks for itself under YOUR PLOT
        lines.append("No scheme is in motion.")
    co = ctx.get("courtship") or {}
    if co.get("with"):
        role = ("You are courting" if co.get("role") == "courter"
                else "You are being courted by")
        if co.get("affair"):
            role = ("You are pursuing an affair with" if co.get("role") == "courter"
                    else "You are being drawn into an affair by")
        line = f"{role} {_s(co['with'])}"
        n = co.get("dates_so_far")
        if n:
            line += f"; {int(n)} meeting{'s' if int(n) != 1 else ''} so far"
        line += ". It goes on at its own pace: the next meeting comes when it comes."
        lines.append(line)
    return lines


def _note(ctx):
    lines = []
    note = ctx.get("note_from_earlier")
    if note:
        lines.append(f"Written {note['hours_ago']} hours ago: {_s(note['text'])}")
    if _s(ctx.get("word_line")):
        lines.append(_s(ctx["word_line"]))
    if _s(ctx.get("refused_line")):
        lines.append(_s(ctx["refused_line"]))
    if ctx.get("search_failed"):
        lines.append("You searched the keep for the lord and did not find him.")
    if _s(ctx.get("stranger_nudge")):
        lines.append(_s(ctx["stranger_nudge"]))
    return lines


def _council(ctx):
    c = ctx.get("council")
    if not c:
        return []
    lines = [f"The matter: {_s(c.get('matter')) or 'the business of the day'}."]
    if _s(c.get("verdict")):
        lines.append(f"How it went: {_s(c['verdict'])}.")
    # bug inbox 20261130-005113 (user: "I'd rather they chat about this
    # amongst themselves rather than ONLY me"): this used to tell all ten at
    # the board that each held back a thing for the lord's ear alone - and
    # all ten came, one after another. The sitting is now first of all talk
    # for the house; the private word is for the one who truly has one.
    lines.append("The others who sat at the board are turning it over too, and "
                 "it is the talk of the house.")
    return lines


def _remember(ctx):
    lines = []
    rec = ctx.get("memories_recent") or []
    old = ctx.get("memories_older") or []
    if rec:
        lines.append("Today and yesterday:")
        for m in rec:
            t = _s(m.get("text") if isinstance(m, dict) else m)
            n = int((m.get("count") if isinstance(m, dict) else 1) or 1)
            if t:
                lines.append(f"- {t}" + (f" ({n} times)" if n > 1 else ""))
    if old:
        lines.append("Older, and still with you:")
        for m in old:
            t = _s((m.get("dated") or m.get("text")) if isinstance(m, dict) else m)
            if t:
                lines.append(f"- {t}")
    if not rec and not old:
        for m in ctx.get("you_remember") or []:
            if _s(m):
                lines.append(f"- {_s(m)}")
    return lines


_HEIR_ORDINALS = {
    2: "second",
    3: "third",
    4: "fourth",
    5: "fifth",
    6: "sixth",
    7: "seventh",
    8: "eighth",
    9: "ninth",
    10: "tenth",
}

_PLOT_AIM_3P = {
    "kill": " to see them dead",
    "undermine": " to bring them low",
    "depose": " to cast them down",
    "betray": " to sell them to their enemies",
}

_PLOT_AIM_2P = {
    "kill": " to see you dead",
    "undermine": " to bring you low",
    "depose": " to cast you down",
    "betray": " to sell you to your enemies",
}


def _clean_shown(val):
    s = _s(val)
    return "" if s == "None" else s


# YOUR PLOT (C2). The words are Opus's (logs/schemes/c2_opus_text.md): the
# means by the plot's aim, a sworn soul's post by the job the plot gave them.
_PLOT_MEANS = {
    "poison": "poison", "blade": "the blade", "council": "the council's vote",
    "dues": "withheld dues", "slander": "slander", "feud": "open enmity",
}
_PLOT_JOB_WORD = {
    "food": "near the food", "key": "on a door", "lockpick": "on a door",
    "blade": "on a door", "voice": "at the council",
}
_PLOT_JOB_DEFAULT = "a willing hand"
_PLOT_STRIKE_DETAIL = {
    "poison": " The poison goes into {target}'s food or cup.",
    "council": " You bring it to the vote.",
    "dues": " The dues are withheld.",
    "slander": " The tale is set loose.",
}


def _plot(ctx):
    """YOUR PLOT: the plot this soul leads or is sworn into, in words only
    (ctx["plot"], snapshot_facts.format_your_plot). Empty when it has none."""
    p = ctx.get("plot")
    if not isinstance(p, dict) or not p.get("plot_id"):
        return []
    target = _clean_shown(p.get("target_shown"))
    leader = _clean_shown(p.get("leader_shown"))
    aim_words = _PLOT_AIM_3P.get(_s(p.get("kind")).lower(), "")
    means = _PLOT_MEANS.get(_s(p.get("aim")).lower())
    by = f", by {means}" if means else ""
    lines = []
    kind = _s(p.get("kind")).lower()
    claimant, beneficiary = (_clean_shown(p.get("claimant_shown")),
                             _clean_shown(p.get("beneficiary_shown")))
    if kind == "depose" and target:          # C8 (Opus text 11-01)
        cw = f" in favour of {claimant}" if claimant else ""
        if _s(p.get("my_role")) == "leader":
            lines.append(f"You lead a plot to put {target} off their seat{cw}.")
        elif leader:
            lines.append(f"You are sworn into {leader}'s plot to put {target} "
                         f"off their seat{cw}.")
    elif kind == "betray" and target:
        tw = f" to {beneficiary}" if beneficiary else ""
        if _s(p.get("my_role")) == "leader":
            lines.append(f"You lead a plot to betray {target}{tw}.")
        elif leader:
            lines.append(f"You are sworn into {leader}'s plot to betray "
                         f"{target}{tw}.")
    elif _s(p.get("my_role")) == "leader":
        if target:
            lines.append(f"You lead a plot against {target}{aim_words}{by}.")
    elif target and leader:
        lines.append(f"You are sworn into {leader}'s plot against "
                     f"{target}{aim_words}{by}.")
    sworn = [f"{_s(r.get('shown'))} ({_PLOT_JOB_WORD.get(_s(r.get('job')), _PLOT_JOB_DEFAULT)})"
             for r in (p.get("recruits") or ()) if isinstance(r, dict) and _s(r.get("shown"))]
    if sworn:
        lines.append(f"Sworn to it: {', '.join(sworn)}.")
    backers = _s(p.get("supporter_count_word"))
    if backers and not backers.startswith("no "):
        lines.append(f"Backing it quietly: {backers}.")
    lines.append("It is ripe." if p.get("is_ripe") else "It is not yet ripe.")
    missing = re.sub(r"^needs\s+", "", _s(p.get("missing_need")))
    if missing:
        lines.append(f"Before it can strike, it still wants {missing}.")
    if _s(p.get("odds_word")):
        lines.append(f"Its chance of success: {_s(p['odds_word'])}.")
    if _s(p.get("risk_word")):
        lines.append(f"The danger of its being found out: {_s(p['risk_word'])}.")
    return lines


def _name_list(rows, post=False):
    """'A, B or C' of the offered people (their perceived names); with `post`,
    each as 'Name (post)'."""
    names = []
    for r in rows or ():
        if not isinstance(r, dict) or not _s(r.get("shown")):
            continue
        names.append(f"{_s(r['shown'])} ({_s(r['post'])})"
                     if post and _s(r.get("post")) else _s(r["shown"]))
    return names[0] if len(names) == 1 else (
        ", ".join(names[:-1]) + " or " + names[-1] if names else "")


def _plot_choice_lines(ctx):
    """The FURTHER CHOICES entries for the plot verbs this soul is offered
    (ctx["plot_choices"]), each only when its gate holds."""
    offered = set(ctx.get("plot_choices") or ())
    tg = ctx.get("plot_targets") or {}
    p = ctx.get("plot") or {}
    out = []
    if "begin_plot" in offered and _name_list(tg.get("begin_plot")):
        out.append(
            f"- begin_plot: begin a plot against {_name_list(tg.get('begin_plot'))}. "
            "It is a secret thing of days, not one deed; others may have to be "
            "drawn in, and any of them may tell.")
    if "recruit" in offered and _name_list(tg.get("recruit")):
        out.append(
            f"- recruit: sound out {_name_list(tg.get('recruit'), post=True)} to join "
            "your plot. It opens a real talk: they may join, refuse, or refuse "
            "and warn the one it is aimed at.")
    if "seek_support" in offered and _name_list(tg.get("seek_support")):
        out.append(
            f"- seek_support: ask {_name_list(tg.get('seek_support'), post=True)} to "
            "back your plot quietly. Every backer makes it likelier to succeed, "
            "and likelier to be found out.")
    if "begin_depose_plot" in offered and tg.get("begin_depose_plot"):
        row = tg["begin_depose_plot"][0]         # C8 (Opus text 11-01)
        tname = _clean_shown(row.get("shown"))
        if tname:
            cl = _clean_shown(row.get("claimant_shown"))
            out.append(
                f"- begin_depose_plot: begin a plot to put {tname} off their "
                f"seat{' and ' + cl + ' on it' if cl else ''}. It is treason "
                "and a thing of weeks; it needs backers, and every backer is "
                "one more who may tell.")
    if "strike_depose" in offered and _clean_shown(p.get("target_shown")):
        out.append(
            "- strike_depose: raise the plot now - call out your backers and "
            f"move against {_clean_shown(p.get('target_shown'))}'s seat.")
    if "sell_secret_letter" in offered and _name_list(tg.get("sell_secret_letter")):
        victim = _clean_shown((tg["sell_secret_letter"][0]).get("victim_shown"))
        if victim:
            out.append(
                "- sell_secret_letter: write to "
                f"{_name_list(tg.get('sell_secret_letter'))} what you know of "
                f"{victim}'s house, for their coin. A letter can be read by "
                "other eyes than the ones it is meant for.")
    if "open_siege_gate" in offered and tg.get("open_siege_gate"):
        victim = _clean_shown((tg["open_siege_gate"][0]).get("victim_shown")
                              or (tg["open_siege_gate"][0]).get("shown"))
        if victim:
            out.append(
                f"- open_siege_gate: unbar a gate to those besieging {victim}'s "
                "walls. It cannot be undone, and it will not stay secret.")
    if "strike_plot" in offered:
        aim, mode = _s(p.get("aim")).lower(), _s(p.get("strike_mode"))
        if aim == "blade":
            detail = (" You will wait for night and take them in their bed."
                      if mode == "arm_night"
                      else f" You fall on {_clean_shown(p.get('target_shown'))}.")
        else:
            detail = _PLOT_STRIKE_DETAIL.get(aim, "").format(
                target=_clean_shown(p.get("target_shown")))
        out.append(f"- strike_plot: spring the plot now.{detail}")
    if "abandon_plot" in offered:
        out.append("- abandon_plot: lay the plot down. What has been done and "
                   "said stays done and said.")
    return out


def _heir_line(h):
    if not isinstance(h, dict):
        return ""
    title_name = _clean_shown(h.get("title_name"))
    holder_shown = _clean_shown(h.get("holder_shown"))
    if not title_name or not holder_shown:
        return ""
    try:
        place = int(h.get("place") or 0)
    except (TypeError, ValueError):
        return ""
    if place < 1:
        return ""
    if place == 1:
        return f"You stand first in line to {title_name}, held now by {holder_shown}."
    if place > 10:
        return f"You stand far down in line to {title_name}, held now by {holder_shown}."
    ordinal = _HEIR_ORDINALS[place]
    ahead_names = []
    for a in h.get("ahead") or ():
        nm = _clean_shown(a.get("shown") if isinstance(a, dict) else a)
        if nm:
            ahead_names.append(nm)
    if not ahead_names:
        return f"You stand {ordinal} in line to {title_name}, held now by {holder_shown}."
    if len(ahead_names) <= 3:
        ahead_str = _join(ahead_names)
    else:
        ahead_str = f"{', '.join(ahead_names[:3])} and others"
    return (
        f"You stand {ordinal} in line to {title_name}, held now by {holder_shown}; "
        f"ahead of you stand {ahead_str}."
    )


def _claim_line(cl):
    if not isinstance(cl, dict):
        return ""
    title_name = _clean_shown(cl.get("title_name"))
    holder_shown = _clean_shown(cl.get("holder_shown"))
    if not title_name or not holder_shown:
        return ""
    line = f"You hold a claim on {title_name}, held now by {holder_shown}."
    exp = cl.get("expires_days")
    if exp is not None and not isinstance(exp, bool):
        try:
            ed = int(exp)
        except (TypeError, ValueError):
            ed = None
        if ed is not None and ed >= 0:
            if ed <= 31:
                span = "the month"
            elif ed <= 92:
                span = "the season"
            elif ed <= 366:
                span = "the year"
            else:
                span = ""
            if span:
                line += f" It lapses within {span}."
    return line


def _known_plot_line(kp):
    if not isinstance(kp, dict):
        return ""
    role = _s(kp.get("my_role")).lower()
    target_is_self = bool(kp.get("target_is_self"))
    leader_shown = _clean_shown(kp.get("leader_shown"))
    target_shown = _clean_shown(kp.get("target_shown"))
    kind = _s(kp.get("kind")).lower()
    aim = (_PLOT_AIM_2P if target_is_self else _PLOT_AIM_3P).get(kind, "")
    if target_is_self and role not in ("leader", "recruit", "supporter"):
        if not leader_shown:
            return ""
        line = f"You know that {leader_shown} plots against you{aim}."
    elif role == "leader":
        if not target_shown:
            return ""
        line = f"You are plotting against {target_shown}{aim}."
    elif role == "recruit":
        if not leader_shown or not target_shown:
            return ""
        line = f"You are sworn into {leader_shown}'s plot against {target_shown}{aim}."
    elif role == "supporter":
        if not leader_shown or not target_shown:
            return ""
        line = (
            f"You have pledged your support to {leader_shown}'s plot "
            f"against {target_shown}{aim}."
        )
    else:
        if not leader_shown or not target_shown:
            return ""
        line = f"You know that {leader_shown} plots against {target_shown}{aim}."
    if _s(kp.get("state")).lower() == "ripe":
        line += " It is ready to strike."
    if role not in ("leader", "recruit", "supporter"):
        stance = _s(kp.get("stance")).lower()
        if stance == "for":
            line += " You would see it succeed."
        elif stance == "against":
            line += " You would see it fail."
    return line


def _know(ctx):
    out = []
    # the plot the soul stands in is told under YOUR PLOT: not twice
    own_plot = _s((ctx.get("plot") or {}).get("plot_id"))
    for kp in (ctx.get("known_plots") or [])[:4]:
        if own_plot and isinstance(kp, dict) and _s(kp.get("plot_id")) == own_plot:
            continue
        pl = _known_plot_line(kp)
        if pl:
            out.append(f"- {pl}")
    out += [f"- {_s(n)}" for n in (ctx.get("news") or [])[:3] if _s(n)]
    # deeds the soul knows of others (deeds.known_lines): fixed narration
    out += [f"- {_s(d)}" for d in (ctx.get("deeds_known") or [])[:4]
            if _s(d)]
    return out


def _feet(ctx):
    rows = ctx.get("reach_rows") or []
    if not rows:
        names = ctx.get("reach") or []
        return [", ".join(_s(n) for n in names if _s(n))] if names else []
    out = []
    for r in rows:
        name = _s(r.get("name"))
        if not name:
            continue
        hint = ""
        if r.get("kind") == "duty":
            role = _s(r.get("duty_role")).replace("_", " ")
            hint = (f"your duty this hour — the {role}, out on the grounds"
                    if r.get("grounds") and role else "your duty this hour")
        elif _s(r.get("hint")):
            hint = _s(r["hint"])
        out.append(f"{name} ({hint})" if hint else name)
    return [", ".join(out)] if out else []


# ---------------------------------------------------------------------------
# The per-soul tail
# ---------------------------------------------------------------------------

# PROMPT TEXT - orchestrator owns wording
TOWN_LEAVE_TEXT = (
    "- take_road_home: leave the lord's company here and take the road home to "
    "{home} alone. It is offered because this stay has gone hard on you; it is "
    "yours to choose. If he is beside you, say your farewell in 'opening'; if "
    "he is not, you go without a word to him.")


def _tail(ctx, licence_text, feed_text, physician_text, span=False):
    """What rides after the dossier, only when it applies: the further choices
    offered to this soul, then the adult licence."""
    age = ctx.get("age")
    # `grown` gates the sexual/romantic choices and the adult licence: the
    # romance floor (18 in the API edition), not the general adult line.
    grown = age is not None and age >= ROMANCE_MIN
    from db import affect as _aff_ir
    _rp_ir = _aff_ir.resting_point(
        list(ctx.get("trait_names") or ()) + list(ctx.get("hidden_traits") or ()),
        ctx.get("outlook", 50))
    _calm_ir = (int(ctx.get("stress") or 0) - _rp_ir) <= 0
    _drink_txt = (
        "- seek_drink: 2h drinking (hall, kitchen or tavern), leaving you drunk for "
        "6h after. Answers boredom, and company if others drink with you."
    ) if (age is not None and age >= CHILD_AGE) else ""
    choices = []
    if _drink_txt and _calm_ir:
        choices.append(_drink_txt)
    sc = ctx.get("scheme") or {}
    if sc.get("kind"):
        choices.append(
            "- press_scheme: advance YOUR SCHEME today instead of days hence.")
    elif ctx.get("offer_begin_scheme", True) \
            and (ctx.get("grudge") or ctx.get("player_grudge")) \
            and not ctx.get("plot") \
            and "begin_plot" not in (ctx.get("plot_choices") or ()):
        # (a soul offered a PLOT against someone is offered that, below, in
        # the scheme's place; a soul with no plot offer keeps the scheme)
        choices.append(
            "- begin_scheme: start a multi-day scheme against the target of "
            "your grudge (will become known in the end; only for a grudge "
            "worth a war).")
    if _drink_txt and not _calm_ir:
        choices.append(_drink_txt)
    if grown:
        choices.append(
            "- private_release: 30m easing bodily want alone (here or at your "
            "'resolve'). Subordinates present are dismissed first; sleepers "
            "see nothing and dark hides much, but any waking witness will "
            "know it of you. Answers touch (less than a shared bed).")
        _seek_at = len(choices)
        choices.append(
            "- seek_intimacy: go to someone you desire (beside you or via "
            "search) and try to bring them to bed in your own manner (blunt "
            "or warming the ground). Subordinates are dismissed first; others "
            "present may witness. They may refuse; a child may result. Choose "
            "whom to bed by your own traits, vows, and values (chaste/loyal "
            "keep bonds; lustful/fickle may stray), weighing household "
            "scandal and personal cost.")
        if ctx.get("bonds_line"):
            # YOUR BONDS (user 11-08, db/fidelity.py): her marriage / affair, on the choice itself
            choices[_seek_at] += " " + ctx["bonds_line"]
        if ctx.get("no_seek_intimacy"):
            # bf1107 B-LOOP-2/3 (code only, no prompt text): idle_engine._romance_offers found no one
            # left to ask today, or none of a nature she wants - the choice is not hers this hour.
            del choices[_seek_at:]
        if not (ctx.get("courtship") or {}).get("with"):
            choices.append(
                "- begin_courtship: set your heart on someone you truly want. "
                "This STARTS A LONG COURTSHIP — meetings over many days at "
                "their own pace, not a passing fancy.")
        if FLIRT_READY and not ctx.get("no_flirt"):   # bf1107 B-LOOP-2/3 (idle_engine._romance_offers)
            choices.append(
                "- flirt: warm, desiring talk with someone beside you whom "
                "you want, going no further this hour. Answers touch slightly "
                "and company.")
    # WRONGS a soul may do (Crimes & Punishment C2b: NPCs have the player's
    # freedom). Offered only when the snapshot found the opening AND the
    # nature for it (ctx["crime_choices"], idle_engine) — never as a menu
    # every soul reads. The cost is said plainly; the choice is theirs.
    crimes = set(ctx.get("crime_choices") or ())
    if "steal" in crimes:
        choices.append(
            "- steal: take a purse from someone beside you or an unguarded "
            "item within reach. Any waking witness will know it of you, and "
            "the victim may bring it to the moot. Answers want or greed.")
    if "strike" in crimes:
        choices.append(
            "- strike: strike someone beside you in anger (a blow, not a "
            "killing). Every waking eye in the room sees it, and the victim "
            "may bring it to the moot. Answers anger only.")
    if "pick_lock" in crimes:
        choices.append(
            "- pick_lock: work a barred door's lock to enter without leave. "
            "The rattle may be heard, and anyone finding you within knows you "
            "broke in. Answers want of what lies beyond.")
    # AFTER AN UNANSWERED KNOCK (seek-trail): offered only at the threshold of
    # a fresh unanswered door (ctx["door_offer"], idle_engine._door_offers).
    door = ctx.get("door_offer") or {}
    _door_room = _the(door.get("room_name")) if door.get("room_name") else ""
    if "enter_uninvited" in (door.get("choices") or ()):
        choices.append(
            f"- enter_uninvited: open the door of {_door_room} and go in "
            "unanswered. Any witness or occupant knows you entered unbidden, "
            "and the room's owner may bring it to the moot. Answers want of "
            "whoever is within.")
    if "listen_at_door" in (door.get("choices") or ()):
        choices.append(
            f"- listen_at_door: stand close at the door of {_door_room} and "
            "listen to learn if anyone is within and whose voice it is. Being "
            "seen with your ear to the wood is remembered. Answers want of "
            "knowing who is within.")
    # THE BRIBE (seek-trail): offered only with a motive, the bribee beside
    # her and coin in hand (ctx["bribe_offer"], idle_engine._bribe_offers).
    _bo = ctx.get("bribe_offer") or {}
    if "bribe" in (_bo.get("choices") or ()) and _bo.get("bribee"):
        choices.append(
            f"- bribe: press coin on {_bo['bribee'].get('name') or 'someone'} "
            f"to drop {_bo.get('matter') or 'the matter'}. If taken, it stays "
            "out of court; if refused, they think worse of you and an officer "
            "knows you tried to buy him. Answers fear of judgement.")
    for _cao in (ctx.get("case_attempt_offers") or ()):
        # C7c: case_attempts.CASE_*_CHOICE_TEXT (Opus-written), filled - never a line written here
        if isinstance(_cao, dict) and _cao.get("target_name") and _cao.get("matter"):
            from db import case_attempts as _ca_rd
            choices.append(_ca_rd.choice_line(_cao))
    for _go in (ctx.get("gossip_offers") or ()):
        if (isinstance(_go, dict) and _go.get("suspect_cid") and _go.get("listener_name")
                and _go.get("suspect_name") and _go.get("deed_words")):
            # C7a: rumours.SUSPECT_CHOICE_TEXT (Opus-written), the guess at who - never a line written here
            from db import rumours as _ru_sus
            choices.append(_ru_sus.SUSPECT_CHOICE_TEXT.format(
                listener_name=_go["listener_name"], deed_words=_go["deed_words"],
                suspect_name=_go["suspect_name"]))
        elif isinstance(_go, dict) and _go.get("listener_name") and _go.get("line"):
            listener_name = _go["listener_name"]
            line = str(_go["line"]).strip().rstrip(".")
            choices.append(
                f"- gossip: tell {listener_name} what you know — {line} (unknown to them; name {listener_name} as target). "
                "Tell common news openly, or scandals/secrets low for their ears alone; it travels on and is remembered "
                "as coming from you. Answers company."
            )
    # THE TALE (CASES C5g-2b): rumours.TALE_CHOICE_TEXT / BRING_CHOICE_TEXT, formatted from the offers
    # (ctx["tale_offers"], ctx["bring_offers"]; the words in them are data, never written here)
    try:
        from db import rumours as _ru_tl
        for _to in (ctx.get("tale_offers") or ())[:2]:
            if isinstance(_to, dict) and _to.get("target_name") and _to.get("deed_words"):
                choices.append(_ru_tl.TALE_CHOICE_TEXT.format(
                    target_name=_to["target_name"], deed_words=_to["deed_words"],
                    motive=_to.get("motive_words") or ""))
        for _bo2 in (ctx.get("bring_offers") or ())[:1]:
            if isinstance(_bo2, dict) and _bo2.get("target_name") and _bo2.get("matter"):
                choices.append(_ru_tl.BRING_CHOICE_TEXT.format(
                    matter=_bo2["matter"], target_name=_bo2["target_name"],
                    motive=_bo2.get("motive_words") or ""))
    except Exception:
        pass
    # PROSELYTISE (CONVERSION V4b, C4): faith_spread.PROSELYTISE_CHOICE_TEXT is a PROMPT (Opus) placeholder, EMPTY
    # until written - while it is, no model is shown the intent (and so none ever chooses it)
    try:
        from db import faith_spread as _fs
        _ptxt = (_fs.PROSELYTISE_CHOICE_TEXT or "").strip()
    except Exception:
        _ptxt = ""
    if _ptxt:
        for _po in (ctx.get("preach_offers") or ())[:1]:
            if isinstance(_po, dict) and _po.get("listener_name"):
                choices.append(_ptxt.format(listener_name=_po["listener_name"],
                                            faith_name=_po.get("faith_name") or ""))
    # THE STAY (visits epic P4): the guest's asks of the lord. visits.ASK_*_CHOICE_TEXT are PROMPTS
    # (Opus), EMPTY until written - while they are, no model is shown the intents (and none chooses them).
    try:
        from db import visits as _vs
        _vtxt = {"ask_to_stay_longer": (_vs.ASK_STAY_CHOICE_TEXT or "").strip(),
                 "ask_leave_early": (_vs.ASK_LEAVE_CHOICE_TEXT or "").strip()}
    except Exception:
        _vtxt = {}
    for _vo in (ctx.get("visit_asks") or ()):
        if isinstance(_vo, dict) and _vtxt.get(_vo.get("intent")):
            choices.append(_vtxt[_vo["intent"]].format(
                listener_name=_vo.get("listener_name") or "the lord",
                days_left=_vo.get("days_left") or 0, hosted_days=_vo.get("hosted_days") or 0))
    choices.extend(_plot_choice_lines(ctx))
    _tl = ctx.get("town_leave")
    if isinstance(_tl, dict) and _tl.get("home"):
        choices.append(TOWN_LEAVE_TEXT.format(home=_tl["home"]))
    _sf = ctx.get("sally_flight")
    if isinstance(_sf, dict) and _sf:
        _rw = ("empty larder" if _sf.get("larder_empty")
               else f"{_sf.get('ration_tier', 'full')} rations")
        choices.append(
            f"- slip_out_sally: slip past the siege lines by the sally port "
            f"(watch risk: {_sf.get('band', 'real')}; {_rw}). "
            + ("You would sooner have your lord's leave first unless desperation leaves no hope."
               if _sf.get("kin") else "If seen, the besiegers will take you or turn you back."))
    if physician_text:
        choices.append(physician_text.strip())
    if feed_text:
        choices.append(feed_text.strip())
    out = []
    if choices and not span:
        out.append("FURTHER CHOICES FOR YOU:\n" + "\n".join(choices))
    if grown and licence_text:
        out.append(licence_text.strip())
    return out


# ---------------------------------------------------------------------------
# The message
# ---------------------------------------------------------------------------

def render(ctx, licence_text="", feed_text="", physician_text="", span=False):
    """The whole user message for one soul's idle decision."""
    sections = [
        (H_MOMENT, _moment(ctx), True),
        (H_WHERE, _where(ctx), True),
        (H_WHO, _who(ctx), False),
        (H_BODY, _body(ctx), False),
        (H_BESIDE, _beside(ctx), True),
        (H_TALK, _talk(ctx), False),
        (H_ELSEWHERE, _elsewhere(ctx), False),
        (H_AWAY_FAR, _away_far(ctx), False),
        (H_SCHEME, _scheme(ctx), True),
        (H_PLOT, _plot(ctx), False),
        (H_NOTE, _note(ctx), False),
        (H_COUNCIL, _council(ctx), False),
        (H_LAST_TALK, [_s(ctx.get("last_talk_rendered"))]
         if _s(ctx.get("last_talk_rendered")) else [], False),
        (H_LETTER, [_s(ctx.get("letter_line"))]
         if _s(ctx.get("letter_line")) else [], False),
        (H_REMEMBER, _remember(ctx), False),
        (H_KNOW, _know(ctx), False),
    ]
    if not span:
        sections.append((H_FEET, _feet(ctx), False))
    parts = []
    for head, lines, always in sections:
        lines = [l for l in lines if _s(l)]
        if lines or always:
            parts.append(head + "\n" + "\n".join(lines))
    parts.extend(_tail(ctx, licence_text, feed_text, physician_text, span=span))
    return "\n\n".join(parts)
