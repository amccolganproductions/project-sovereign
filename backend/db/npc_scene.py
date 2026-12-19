"""Two souls, talking, with nobody watching — unless somebody is.

The keep has always been able to make an NPC walk across it to find someone. What
it could not do was let them SAY anything when they arrived: idle's `_finish_found`
bumped an urge, wrote a note, and stopped. This is the thing that was missing.

THE PLAYER'S PRESENCE CHOOSES THE CHANNEL, NEVER WHETHER IT HAPPENS
-------------------------------------------------------------------
A conversation between two NPCs is not a cutscene the player is locked out of, and
it is not a thing that politely refuses to occur while a lord is in the room.
Where the player is standing decides only how they hear it:

  * The player is elsewhere            -> it runs unseen. Witnesses, rumor, memory.
  * The player is in the room          -> he HEARS it, in real words: each line
                                          rides the idle pulse to the client
                                          (pop_scene_talk), which hangs it over
                                          its speaker as a speech bubble - a
                                          whispered line as the veil - and the
                                          bubble carries the one Join button
                                          (/api/scene/join). No panel, no pause.
                                          Speak to either of them and the other
                                          bids to join — `_seed_join_from_recent_chat`
                                          has waited a long time for something
                                          worth joining.
  * The player is in a PARLEY with them -> it IS the player's parley. No scene of
                                          our own: the two speak inside their
                                          session, which is exactly what /api/banter
                                          already does.

The channel is chosen PER TURN, so a lord who walks in mid-sentence simply starts
hearing it, and one who walks out stops.

THE PACE DEPENDS ON WHETHER ANYONE IS LISTENING
-----------------------------------------------
NOBODY IN THE ROOM: the scene runs flat out. It takes the pump's single-flight LLM
slot and HOLDS it until the conversation ends; the league does not think in
between. That is not a compromise, it is the point — two AIs talking do not pause
for a human to read a line and type a reply, so the whole exchange is over in the
time one soul would have spent brooding. Interleaving the league between lines
would buy nothing (the slot is busy either way) and would leave the keep clogged
with half-finished thoughts while a conversation crawled.

THE LORD IS IN THE ROOM: he is READING it. Lines that arrive faster than a person
can read are lines a person never read — the conversation would blur past him in a
second and he would have watched nothing. So each line is followed by a BEAT long
enough to read it, scaled to its length.

The scene keeps the slot THROUGH the beat, idle though it is. Lending the gap to
the league looks like thrift and is a trap: the slot is single-flight, so a league
job dispatched into a beat is still in flight when the beat expires, the scene
cannot take the slot back, and the conversation starves mid-sentence. (It did.)

The scene is CLOCKLESS either way, like banter — it advances per pump, not per
game-minute, so a lord standing perfectly still still hears it unfold.

The two inside it are busy (parley_session.busy_cids) and take no other errands,
in the same way the pump has always excluded whoever stands in the player's parley.

ONE AT A TIME
-------------
The keep holds one background conversation. A second soul who decides to seek
someone out while a scene is running is DEFERRED, not denied: they keep their urge
and the league offers it again. Every line is an LLM call on the one background
slot, and a keep where six couples talk at once is a keep whose idle engine does
nothing else.

THE WALK (2026-10-05)
---------------------
The scene lane's prompt has always promised that a `go` act means "you will truly
walk there" and a `lead` act "the one you speak with comes too" - and in a
background scene nothing ever moved: every lead/follow/goto mechanism was built
around the PLAYER, and the act was dropped on the floor. A courtship date spent
thirteen turns saying "almost there" to a courtyard it never left.

(THE CONDUCTOR, 2026-10-06 - read this before "ONE AT A TIME" and "THE PACE"
above, whose picture of the scene HOLDING the slot is the old one.) A scene line
is now a job on the idle pump's pipeline, one of two kinds of work that take
turns on the single-flight slot: `advance_prepare` picks the speaker and builds
the prompt on the request thread, a background thread makes the model call, and
`advance_commit` - the next pulse - parses, feels, records and does the scene's
own bookkeeping on the request thread again. While a live scene and a league soul
both have work, the pump alternates them one for one; with only one kind of work
it gets every turn. The slot is still single-flight, so a second job is never
started while one is in flight. `advance` (synchronous, build + call + commit in
one go) remains for every other caller.

(PHASE 3, 2026-10-06 - "THE LORD IS IN THE ROOM" above is the old picture: its
reading beat died long ago and its game-minute gate has died now.) A scene the
lord can hear runs at exactly the pipeline's pace, like one nobody hears: no
free lines, no freeze on his clock, no panel. What he hears he SEES as speech
bubbles (`_hear` queues each line, the pulse carries it - `pop_scene_talk`), and
the bubble carries the one Join button. Hearing a line spends no game time:
the clock is the player's alone, and nothing here advances it.

A scene now has a small state machine for it (two-handers only):

  none -> PENDING   a speaker's turn carries a `lead`, or a `go` to a place that
                    can be reached: that is a PROPOSAL {by, to, name}. Nobody
                    moves. The OTHER soul's prompt tail says so (scene_note).
  PENDING -> none   the other soul's NEXT turn answers: a `follow` act, or a
                    `go`/`lead` to the SAME place, ACCEPTS; anything else lets it
                    lapse. One turn to answer.
  PENDING -> WALKING  accepted: both souls are handed to the idle engine's own
                    goto lane (idle_engine._begin_goto / _advance_gotos - the
                    same legs, door law and stall rules as any soul crossing the
                    keep). Whoever asked LEADS (the narration names them so)
                    and the two take their first step on the same pulse and
                    keep step, so they cross the keep together. No LLM turns
                    run while they walk, and the scene does NOT close as
                    'they parted' because their rooms differ mid-route.
  WALKING -> talk   both stand in the target room: the scene's room becomes it,
                    the walk clears, and the talk resumes on the next pulse.
  WALKING -> closed the route failed (a barred door, a soul pulled away by an
                    errand or summons, no progress): the scene closes with the
                    reason logged.

The narration ('X leads Y toward P', 'X and Y come into P') is fixed text filed
beside the spoken lines as stage directions - narration, never a soul's voice.

Two guards stand over it (see WALK_TOPUPS_PER_SCENE): only a talk's FIRST arrival
tops the turn budget up (it was the first three; a date circled four rooms for
forty lines on 10-05, Hall -> Buttery -> Pantry -> Undercroft - a second walk
works but buys nothing), and a place named like the room they stand in is not a
proposal - the live run showed two souls "leading" each other from garderobe to
garderobe, every arrival buying a fresh budget.

JOINING (THE CONDUCTOR, PHASE 4, 2026-10-06)
--------------------------------------------
A scene is no longer a pair. It has up to MAX_SCENE_SPEAKERS speaking members: the
two who opened it (`a`, `b`) and the JOINERS (`sc["joiners"]`) - souls who heard it
from the room's edge and stepped in (idle_engine's `join_talk`: `can_join`, then
`join`). Everything that used to say "the two of them" says "the cast"
(`members`): the next speaker is whoever has spoken LEAST recently, never the one
who just spoke; a joiner's `opening` is their first line and is spoken next; every
member has the tone's per-side budget, a joiner's starting the moment they join;
the earshot is everyone in the room who is NOT in the cast; and a member who
walks off, or says farewell, LEAVES while two or more remain (`_depart` - the talk
goes on, and they may not rejoin) - with two left a farewell closes the talk, as it
always did. A walk is for TWO: a scene with more than two members does not walk
(`_two_hander`).

WHO HEARD WHAT. `line_ears` runs beside `lines`: for each line, the cids who stood
in the room outside the talk when it was said. It is the record the idle dossier's
TALK IN THE ROOM reads (`overheard_by`): a soul who walked in half-way has not
heard what came before her, and a line spoken low reaches her as the veil.
"""
import math
import re
import sys
import threading
import time

GO_ARRIVAL_HOLD_MIN = 20
_TURN_TLS = threading.local()
_last_interrupted = None

MAX_TURNS_EACH = 15     # then the scene is over, whatever was or was not said
# HOW MANY MAY SPEAK IN ONE SCENE (phase 4: join_talk): the pair that opened it
# and up to two who stepped in. A fifth is refused at the door (`can_join`).
MAX_SCENE_SPEAKERS = 4
# A courtship DATE's own per-side cap (user, 2026-10-06: the 15 of a full scene
# let a date run thirty lines and hog the idle engine - halve it). romance_engine's
# DATE_MIN_LINES (4) still decides whether a meeting counted as a date at all.
DATE_TURNS_EACH = 8
SCENE_MAX_MIN = 240     # a hard stop in GAME time: no talk outlives four hours

# The walk (see THE WALK above). WALK_MAX_TICKS bounds the walking state in
# pulses - a backstop under the goto lane's own give-up, so a walk that stalls
# silently can never hold the one background slot for ever.
WALK_MAX_TICKS = 40
WALK_PURPOSE = "scene_walk"     # idle_engine._advance_gotos' name for our walk
# ARRIVAL TOPS UP THE TURN BUDGET (user, 2026-10-05): a date that spent its
# turns arranging the walk still gets a real conversation at the new place, so
# every soul arrives with AT LEAST this many turns left (never more than the
# scene's own max, never fewer than they already had).
WALK_TOP_UP_TURNS = 5
# TWO GUARDS THE LIVE RUN FORCED (scene_walk_scenario, 2026-10-05) - not in the
# brief, both cheap to lift:
#  * only the first WALK_TOPUPS_PER_SCENE arrivals of a talk top the budget up.
#    The top-up above means every arrival buys a fresh budget, and a model that
#    proposes "a walk" on its first turn in every room can chain walks for ever
#    - the clock that would end such a scene (SCENE_MAX_MIN) is the LORD's and
#    does not move while he is away. Four walks in forty pulses was observed,
#    and with a cap of three a date still circled four rooms for 40+ lines
#    (10-06 log: Morag and Richard, Hall -> Buttery -> Pantry -> Undercroft), so
#    the cap is ONE: the first arrival tops up, later walks buy no turns.
#    Past the cap the walks still WORK (a cap on walking would bring back the
#    "almost there" talk of a walk that never happens - also observed); they
#    just stop buying turns, so the budget ends the wandering.
#  * a proposal whose place carries the SAME NAME as the room they stand in is
#    nowhere new. A keep has a garderobe on every floor, the prompt lists them
#    all as "Garderobe", and the same two souls "led" each other from one
#    garderobe to the next, three times running.
WALK_TOPUPS_PER_SCENE = 1
# The invited soul's line, volatile side of the prompt (resolve_turn's
# scene_note -> run_dialogue_generation's turn_note). THE TEXT IS FIXED BY THE
# USER'S BRIEF - do not reword it.
WALK_INVITE = ("{leader} WOULD HAVE YOU WALK WITH THEM — to {place}. To go "
               "along, list a 'follow' act this turn; to stay where you are, "
               "list none, and let your words say so.\n")
# Appended for a pair in a hold that walks (arm-in-arm, hand in hand) -
# orchestrator's text, 2026-10-11: going along keeps the hold, and so does
# staying.
WALK_INVITE_HELD = ("You hold each other: go along and you walk there "
                    "together, still holding; stay, and neither of you "
                    "moves.\n")
# THE WALK IS DONE (orchestrator's text, 10-05): each soul's first turn after
# an arrival says so. Without it the live run's pair read "room by room" as a
# walk they must step themselves - "we are almost there... just a few more
# steps" - and led on into the next room, then back, six times over.
# A walk the door refused (orchestrator's text, 2026-10-12): the next speaker's
# volatile tail, once. Fixed - do not reword.
WALK_BARRED = ("The door to {place} would not open to you. You stand together "
               "in {here} still.\n")
WALK_ARRIVED = ("YOU HAVE ARRIVED — you and {other} have walked to {place} "
                "and stand there now, where you meant to go. The walk is "
                "done; your talk goes on here.\n")

# The scene tones that are ROMANTIC (the minor fence, 2026-10-04): open_scene
# refuses them between a pair with a minor, or a soul of unknown age, in it.
# `flirt` (2026-10-06) joined: idle_engine._execute fences it at the door, and
# this is the backstop under that door, as it is for a proposition.
ROMANTIC_TONES = frozenset({"proposition", "flirt"})

# ORCHESTRATOR TEXT (2026-10-06): the directive of a soul who stepped into a
# talk already under way (join_talk), in place of a tone's mover/other line.
JOINER_DIRECTIVE = ("You stepped into this talk of your own accord — they did "
                    "not call you over. Say what brought you, hear what they "
                    "answer, and take your leave when it is said; a talk you "
                    "joined is still theirs.")

# Scene TONES (scene hardening M4): a casual word is not a courtship date.
# Each tone sets a turn budget (LLM calls are the realm's dearest coin — a
# passing talk must not spend thirty of them) and a per-side directive that
# rides system_extra, scene-stable, on the cached side of the KV split.
# Dates take DATE_TURNS_EACH and their own romance directives.
# THE BUDGETS, per side (user, 2026-10-06): talk 4, meet 5, errand 7, confront 5,
# proposition 8, flirt 5 - and a toned scene or a date TELLS each speaker its
# budget on the volatile tail of every turn (see _told_budget below).
# THE RECRUITMENT SCENE (Epic C2 part 2): one conspirator sounds another out.
# Wording by the orchestrator (logs/schemes/c2_opus_text.md) - paste only.
SCENE_TONE_RECRUIT_MOVER = (
    "You have come to sound this person out for a dangerous business: a plot of yours against someone. Treason is "
    "not blurted. Warm the ground as your own nature runs, test where their loyalties lie, and come to the asking "
    "only if the talk gives you cause to trust them - or not at all if it does not. If others can hear you, speak "
    "low or draw them aside before you come to it. You may say as much or as little of the plot as you judge safe; "
    "whatever you tell them, they will know.")
SCENE_TONE_RECRUIT_OTHER = (
    "Someone is sounding you out, and it may be working up to something dangerous. Answer as yourself. If it comes "
    "to a plain asking, weigh it as your own loyalty, fear, ambition, honour and heart run - toward the one asking "
    "and toward the one it is aimed at - and answer it: join them, refuse and hold your tongue, or refuse and "
    "resolve to warn the one it is aimed at or your lord. Nothing obliges you either way.")
# THE BLACKMAIL SCENE (Epic C7): one soul seeks another out in the keep to put a price on a secret.
# Wording by the orchestrator (logs/schemes/c7_opus_text.md section 2) - paste only. The mover's
# {deed_line} / {demand_line} are filled at open (open_scene); the target's answer is its OWN
# comply / refuse act, consumed in the turn that carries it (advance).
SCENE_TONE_BLACKMAIL_MOVER = (
    "You have sought this person out because you know a thing they would have kept hidden: {deed_line}. You mean to "
    "put a price on your silence - {demand_line}. Come to it as your own nature runs, say it plainly enough to be "
    "understood, weigh how they take it, and keep to the matter.")
SCENE_TONE_BLACKMAIL_OTHER = (
    "This person knows something of yours that you would rather no one knew, and means to make you pay for their "
    "silence. Answer as yourself: your pride, your fear, your purse and your loyalties decide it. When you have made "
    "up your mind, commit it with an act - comply, or refuse.")
SCENE_TONES = {
    # CASES C7b: an officer questions a soul about a case (4 turns). The asker's directive is filled at
    # open (dialogue_dynamic_ext.DYN_QUESTION_SCENE_ASKER); the one asked carries the testimony block.
    "question": {"turns": 2, "mover": "", "other": ""},     # two each: four in all, and the one answer
    "blackmail": {
        "turns": 5,
        "mover": SCENE_TONE_BLACKMAIL_MOVER,
        "other": SCENE_TONE_BLACKMAIL_OTHER,
    },
    "recruit": {
        "turns": 6,
        "mover": SCENE_TONE_RECRUIT_MOVER,
        "other": SCENE_TONE_RECRUIT_OTHER,
    },
    "talk": {
        "turns": 4,
        "mover": ("This is LIGHT COMPANY — a passing talk where you both "
                  "stand, not a council. Speak as yourself, briefly, of "
                  "small true things; part naturally when the words run "
                  "out."),
        "other": ("Someone has fallen into talk with you — light company, "
                  "not a council. Answer as yourself, briefly; part "
                  "naturally when the words run out."),
    },
    "meet": {
        "turns": 5,
        "mover": ("You and they are STRANGERS — this is a first meeting "
                  "you chose to make. You do NOT know their name: never "
                  "speak a name you have not been given. Judge them by "
                  "dress and bearing, offer your own name if it serves "
                  "you, ask after theirs and their business — one learns "
                  "of a person through talk and watching. Take their "
                  "measure; court nobody on an hour's acquaintance."),
        "other": ("A STRANGER has approached you and struck up a word. You "
                  "do NOT know their name: never speak a name you have not "
                  "been given. Take their measure by dress, bearing and "
                  "speech; give your own name only if it serves you."),
    },
    "errand": {
        "turns": 7,
        # seek_person ALWAYS opens this scene (2026-10-06), whether the quarry
        # stood beside the seeker or was found after a walk — so neither side
        # is told the keep was crossed.
        "mover": ("You sought them out to speak with them — you came with "
                  "business, news, a request or your regard. Say it truly, "
                  "hear their answer, and part when it is said."),
        "other": ("They have sought YOU out — they came with some business "
                  "or word. Hear them out and answer as yourself; part when "
                  "it is said."),
    },
    "proposition": {
        # THE CONSENT PARLEY (2026-09-09). A soul who wants another's bed
        # comes and ASKS, in words, and the other answers in words — whoever
        # the target is, lover, spouse or otherwise. What follows is judged
        # by the referees already in the loop: the bed referee reads the
        # exchange mid-scene, the reckoning settles hearts and intimacy at
        # close. Nothing here mints a lover: a courtship DATE is the thing
        # that makes a lover as well as beds them, and this is not a date —
        # open_scene refuses the romance dressing for this tone.
        "turns": 8,
        "mover": ("You have come wanting their bed. Begin as your own "
                  "nature runs: a blunt and lustful soul may say it in the "
                  "first breath, but most people warm the ground first — a "
                  "look held, a jest, a touch, a question with something "
                  "behind it — and ask only when the talk has warmed, or not "
                  "at all if it has not. If others can hear you, draw them "
                  "aside or speak low before you come to it. A refusal ends "
                  "the matter, and you do not press it. Where the two of you "
                  "go, and whether anyone sees, is yours to settle in the "
                  "talk."),
        "other": ("Someone is warming toward you, and may be working up to "
                  "more. Answer the warmth as yourself — return it, "
                  "misread it, enjoy it, or cool it — and if it comes to a "
                  "plain asking, answer that as your own nature, heart, vows "
                  "and station run: accept, refuse, or put them off. Nothing "
                  "obliges you either way, and a refusal may be as plain or "
                  "as kind as you please."),
    },
    "flirt": {
        # FLIRT (user, 2026-10-06): the idle intent `flirt`. Play between two
        # grown souls with someone BESIDE the mover - warmth and wanting in the
        # talk, and no further this hour. Not a proposition (nothing is asked
        # of anyone) and not a date. ORCHESTRATOR TEXT - do not reword.
        "turns": 5,
        "mover": ("You want them, and this hour you let it show — in your "
                  "eyes, in your words, in how near you stand — the way "
                  "your own nature does it, boldly or sidelong. It goes no "
                  "further than talk and a touch this hour; whether they warm "
                  "to it is theirs to decide."),
        "other": ("They are flirting with you: warmth and wanting in their "
                  "words and their bearing. Answer as yourself — warm to "
                  "it, turn it aside, or cool it — as your own heart "
                  "toward them and your vows run."),
    },
    "confront": {
        "turns": 5,
        "mover": ("You have come to HAVE IT OUT with them. Name the wrong "
                  "done to you and press it — angry, cold or wounded as "
                  "your nature runs. This is a confrontation, not a "
                  "courtesy call; do not let them slide from it."),
        "other": ("They have come at you in anger, and mean to have it "
                  "out. Meet it as your nature runs — deny, defy, soothe, "
                  "or strike back; the household will hear of how you "
                  "carried it."),
    },
}

# THE BUDGET IS TOLD (user, 2026-10-06: "so they know they need to get whatever
# information they intend to impart out quickly"). Volatile side ONLY - these
# lines ride the turn's user-message tail (resolve_turn's budget_note), never
# system_extra and never the cached system prompt (the KV law): the count
# changes every turn and would break the slot's prefix.
#   FIRST - the speaker's first prompt in this talk: how many lines each side has.
#   LEFT  - every later turn: how many lines THIS speaker has left (the line
#           being written counts, so the number is never below two here).
#   LAST  - the speaker's last line: it is the last, so they close the talk.
# Format fields: {each} = the scene's per-side cap, {left} = this speaker's
# lines remaining, THIS ONE counted.
# ORCHESTRATOR TEXT (reviewed 2026-10-06)
BUDGET_FIRST = ("THE LENGTH OF THIS TALK: each of you has {each} lines in it, "
                "and then it is over. Get across early what you mean to say.\n")
# ORCHESTRATOR TEXT (reviewed 2026-10-06)
BUDGET_LEFT = ("You have {left} lines left in this talk, this one among "
               "them.\n")
# ORCHESTRATOR TEXT (reviewed 2026-10-06)
BUDGET_LAST = ("This is your LAST line in this talk. Say what remains, and "
               "close the talk.\n")
# ORCHESTRATOR TEXT (user 11-08: consent is always the soul's own answer to an
# offer, as in any talk). A proposition scene whose lines ran out with nothing
# offered gives the seeker one more line under PROPOSITION_MOMENT; an offer
# made then gives the other one more under PROPOSITION_ANSWER.
PROPOSITION_MOMENT = ("THE MOMENT HAS COME. This is your last line in this "
                      "talk, and the choice is yours. If you want to go "
                      "further with them, here and now, make that offer as "
                      "your deed in this line, and they will answer it. If "
                      "you do not, let the moment pass in your own way, and "
                      "close the talk.\n")
PROPOSITION_ANSWER = ("This is your LAST line in this talk. Answer what they "
                      "have just offered you, as you truly would, and close "
                      "the talk.\n")

# THE LENGTH RULE FOLLOWS THE TONE (user, 2026-10-06). main.run_dialogue_generation
# ends a background scene's prompt with "A SCENE, NOT A SPEECH", which used to be
# the one text every scene read - confrontations and dates included, told they
# were "two people talking in passing". It is chosen by the scene's tone now
# (sess.scene_tone, set in open_scene; a date is "date"): talk and meet keep
# today's text byte for byte (LENGTH_RULE_PASSING, moved here from main.py), and
# any scene with no tone - a bite's, a handoff, a stand-in sess - reads it too.
LENGTH_RULE_PASSING = ("\nA SCENE, NOT A SPEECH: this is two people talking in "
                       "passing. Say your piece in two or three spoken "
                       "sentences and at most two beats, then let the other "
                       "answer — the voluble may run a sentence longer, never a "
                       "paragraph.")
# ORCHESTRATOR TEXT (reviewed 2026-10-06)
LENGTH_RULE_ERRAND = ("\nA SCENE, NOT A SPEECH: one of you has brought a "
                      "matter, and the lines are few. Say it in a few spoken "
                      "sentences and at most two beats, then let the other "
                      "answer — never a paragraph.")
# ORCHESTRATOR TEXT (reviewed 2026-10-06)
LENGTH_RULE_CONFRONT = ("\nA SCENE, NOT A SPEECH: this is a quarrel, and "
                        "quarrels are said in short hard lines. Speak in a few "
                        "spoken sentences and at most two beats, then let the "
                        "other answer — never a paragraph.")
# ORCHESTRATOR TEXT (reviewed 2026-10-06)
LENGTH_RULE_PROPOSITION = ("\nA SCENE, NOT A SPEECH: this is a private, "
                           "careful exchange. Speak in a few spoken sentences "
                           "and at most two beats, then let the other answer — "
                           "never a paragraph.")
# ORCHESTRATOR TEXT (reviewed 2026-10-06)
LENGTH_RULE_DATE = ("\nA SCENE, NOT A SPEECH: this is an evening spent "
                    "together, and it is a conversation. Speak in a few spoken "
                    "sentences and at most three beats, then let the other "
                    "answer — never a paragraph.")
# ORCHESTRATOR TEXT (user's flirt, 2026-10-06)
LENGTH_RULE_FLIRT = ("\nA SCENE, NOT A SPEECH: this is play between two people, "
                     "and play is quick. Speak in a few spoken sentences and at "
                     "most two beats, then let the other answer — never a "
                     "paragraph.")
# THE COUNCIL'S DEBATE (bug inbox 10-21, the council sits without you): the
# table's own driver (db/council_absent) writes a councillor's line on the
# question before the board through this same builder, with
# sess.scene_tone = 'council'. ORCHESTRATOR REVIEWS THIS TEXT.
LENGTH_RULE_COUNCIL = ("\nA SITTING, NOT A SPEECH: you speak at the council's "
                       "board, and others wait to be heard on the same "
                       "question. Say your piece on it in two or three spoken "
                       "sentences and at most one beat, then give the floor "
                       "to the next — never a paragraph.")
LENGTH_RULE_RECRUIT = ("\nA SCENE, NOT A SPEECH: this is a guarded, low-voiced exchange. Speak in two or three "
                       "spoken sentences and at most two beats, then let the other answer - never a speech.")
LENGTH_RULES = {
    "blackmail": LENGTH_RULE_CONFRONT,
    "recruit": LENGTH_RULE_RECRUIT,
    "talk": LENGTH_RULE_PASSING,
    "meet": LENGTH_RULE_PASSING,
    "errand": LENGTH_RULE_ERRAND,
    "confront": LENGTH_RULE_CONFRONT,
    "proposition": LENGTH_RULE_PROPOSITION,
    "flirt": LENGTH_RULE_FLIRT,
    "date": LENGTH_RULE_DATE,
    "council": LENGTH_RULE_COUNCIL,
}


def length_rule(tone=None):
    """The background lane's length rule for a scene of this tone (None, or any
    tone not listed, reads today's 'in passing' text)."""
    return LENGTH_RULES.get(tone, LENGTH_RULE_PASSING)


def _told_budget(sc, cid):
    """The budget line for THIS speaker's turn, or None when the scene tells
    none. Read off the scene's real counters, so the walk's arrival top-up
    (turns pulled back so a soul arrives with at least WALK_TOP_UP_TURNS left)
    is already in the number.

    A scene tells its budget when it has a TONE or is a DATE; a bite's scene
    (its own two-line premise) and any other tone-less scene tell nothing.

    `left` counts the line being written. The mover's staged opening is
    spoken without a prompt and is already in `turns`, so the mover's first
    prompted line is told as a first line with the count that really remains."""
    # user 11-08: the proposition's extra lines (see _moment_step) carry their own
    # notes in place of the told budget.
    _mo = sc.get("moment")
    if _mo and _mo.get("stage") == "seeker" and cid == _mo.get("seeker"):
        return PROPOSITION_MOMENT
    if _mo and _mo.get("stage") == "answer" and cid == _mo.get("other"):
        return PROPOSITION_ANSWER
    if not (sc.get("tone") or sc.get("date")):
        return None
    cap = int(sc.get("max_turns") or MAX_TURNS_EACH)
    left = cap - int((sc.get("turns") or {}).get(cid, 0))
    if left <= 0:
        return None
    told = sc.setdefault("budget_told", {})
    if left == 1:
        told[cid] = True
        return BUDGET_LAST
    if not told.get(cid):
        told[cid] = True
        return BUDGET_FIRST.format(each=cap, left=left)
    return BUDGET_LEFT.format(left=left)


# THERE IS NO GATE: A SCENE THE LORD CAN HEAR RUNS AT THE PIPELINE'S PACE.
#
# There used to be two gates, then one. A reading beat in REAL seconds, then a
# game-minute gate (`beat_min`) that held a talk the lord was watching: four
# free lines (FREE_HEARD_LINES), then the scene froze until he spent a minute
# (MINUTES_PER_HEARD_LINE) - by walking, or by pressing "Let them talk on"
# (/api/scene/listen). The reason was real: the world clock is the player's
# alone ("Player-only clock"), time moves only when he acts, so a talk he stood
# in front of had no way to wait for him except on his minutes.
#
# The user retired it (2026-10-06, the conductor's phase 3): "I'm not sure I
# actually like the 4 free lines thing or the dialogue box that opens, I always
# find it a bit annoying when in game." A line is now just a line, whoever is
# standing there: it comes when the pipeline brings it, and the lord SEES it as
# a speech bubble over its speaker (`_hear` / `pop_scene_talk`), with one Join
# button on the bubble.
#
# NOTHING HERE BILLS THE LORD GAME TIME FOR A LINE HE OVERHEARS. The old gate
# never charged him either - it made the talk WAIT for minutes he spent for his
# own reasons - and the one thing that did charge a minute for listening, the
# listen endpoint, is a no-op now. The only minute a scene costs him is the one
# he spends by stepping INTO it (/api/scene/join: the beat they take to make
# room for him).

_scene = None           # the live scene dict, or None

# WHAT THE LORD HEARD, FOR THE PULSE TO CARRY (the bubbles). One list for the
# whole module, not a field on the scene, so the last line of a talk survives
# the talk's own close (a farewell is spoken and the scene closes in the same
# breath). Each entry is a finished bubble - {key, cid, name, text, whisper} -
# with the lord's own labels and the veil already applied: the pulse only
# groups and sends. `over` holds the keys of exchanges the lord had been hearing
# that have closed, so the client can take their Join buttons away.
_talk = {"lines": [], "over": []}
# A heard line the pulse never came for (a menu froze the drip, the lord walked
# the keep for a minute) is a stale bubble, not news: past this age it is dropped
# unshown. Real seconds - it is about the screen, not the world's clock.
TALK_STALE_S = 60.0


def live():
    return _scene


def was_interrupted_for(cid, room_id, now_min, *, sess=None):
    """Return interrupted line ONLY if a real prior scene with `cid` in `room_id` was interrupted."""
    if not cid or not room_id or (sess is not None and (not getattr(sess, "has_player", False) or len(getattr(sess, "history", ()) or ()) > 1)):
        return None
    rec = _last_interrupted
    if rec and rec.get("room") == room_id and cid in (rec.get("cids") or ()) and 0 <= int(now_min or 0) - int(rec.get("at_min") or 0) <= 15:
        return rec.get("line") or None
    sc = _scene
    if sc and sc.get("room") == room_id and cid in set(member_cids(sc)) and sc.get("lines") and not getattr(_TURN_TLS, "in_scene_gen", False):
        st = _stage_flags(sc, len(sc["lines"]))
        return next((ln for i, ln in enumerate(sc["lines"]) if not st[i]), None)
    return None


def _ensure_whisper_proximity(conn, sc, speaker_cid, target_cid, now_min, locations=None):
    if not sc or sc.get("threshold"): return False
    from db import body_truth as _bt_wp
    return _bt_wp.ensure_whisper_proximity(conn, sc.get("room") or (locations or {}).get(speaker_cid), speaker_cid, [target_cid], now_min, sess=sc.get("sess"), locations=locations)


def _record_scene_last_parley(sc, who_list, reason):
    try:
        from db import idle_engine as _ie_lp
        at_min, cast, labels = int(sc.get("last_now_min") or sc.get("opened_min") or 0), members(sc), sc.get("labels") or {}
        for who in who_list:
            vm = labels.get(who["cid"]) or {}
            partners = [vm.get(w["name"], w["name"]) for w in cast if w["cid"] != who["cid"] and w.get("name")]
            _ie_lp._note(who["cid"])["last_parley"] = {"min": at_min, "how": reason or "the talk ended", "with": " and ".join(partners) if partners else "someone"}
    except Exception: pass


def members(sc=None):
    """The scene's SPEAKING cast, in the order they came: the mover, the one
    they sought, then each joiner. ({cid, name} dicts; the live scene when none
    is given, [] when there is none.)"""
    sc = _scene if sc is None else sc
    if not sc:
        return []
    return [sc["a"], sc["b"]] + list(sc.get("joiners") or [])


def member_cids(sc=None):
    """The cast's ids, in order - what every lane that must not touch a soul
    mid-sentence (the league, the sending-out, a summons) asks."""
    return [m["cid"] for m in members(sc)]


def _exchange_key(sc):
    """The exchange's own key, fixed when it opened: `<a cid>|<b cid>` of the
    pair that began it. The client groups a talk's bubbles by it, so it must
    not change when a member leaves and the pair is re-struck."""
    return sc.get("key") or f"{sc['a']['cid']}|{sc['b']['cid']}"


def _note_talk_over(sc):
    """A talk the lord had been hearing is over - closed, or walked off down
    the keep (the join door refuses a walking scene too): tell the pulse, so the
    client takes the Join button off its bubbles."""
    if sc.get("talk_shown"):
        _talk["over"].append(_exchange_key(sc))
        del _talk["over"][:-3]


# THE LORD'S OWN PARLEY IS NOT AN AUDIENCE (user, 2026-10-05; kept).
#
# While his own parley is open a scene in his room still talks, one line per
# pulse, and each line still reaches the client as a bubble (flagged ambient
# there, so it never knocks the parley's own speaker off the stage). Two things
# differ under his parley, and both are on this side of the wire:
#
#   * the bubble carries NO Join button: he is mid-conversation and the join
#     door takes both souls into a parley of his own (pop_scene_talk says
#     `joinable: false`, and the door itself refuses);
#   * a line does not START its LLM call while his own turn is being generated
#     (advance, parley_session.player_turn_inflight): one GPU, and his reply
#     comes first. The next pulse tries again.
def _lord_in_parley():
    try:
        import parley_session as _ps
        return bool(_ps.player_parley_busy())
    except Exception:
        return False


def _lord_turn_inflight():
    try:
        import parley_session as _ps
        return bool(_ps.player_turn_inflight())
    except Exception:
        return False


def audible_room():
    """The room a passer-by could HEAR a conversation in: the live scene's,
    once real words have landed — and never while the two of them whisper
    (a lean-in makes no murmur; the adjacent-presence contract promises
    'a real, NON-WHISPERED conversation'). Feeds the door-murmur cue: a
    background scene used to be soundless from the next room because its
    record only surfaced with the lord standing inside."""
    sc = _scene
    if not sc or not sc.get("lines"):
        return None
    if sc.get("walk"):
        return None     # two souls walking say nothing: no murmur on the way
    # The LAST SPOKEN line decides - a filed stage direction (a wordless turn's
    # beat, the walk's narration) is no voice at the door - and a scene with
    # only those has said nothing audible yet.
    stage = _stage_flags(sc, len(sc["lines"]))
    spoken = [i for i in range(len(sc["lines"])) if not stage[i]]
    if not spoken:
        return None
    lows = sc.get("line_low") or []
    last_low = lows[spoken[-1]] if spoken[-1] < len(lows) else False
    if sc["sess"].whispering or last_low:
        return None
    return sc.get("room")


def _main():
    return sys.modules.get("main")


def _model_up():
    """Is there a model that can answer for the souls? (scene_consent.model_available; a
    broken read is False, so the old fallback is what it gets.)"""
    try:
        from db import scene_consent
        return bool(scene_consent.model_available(getattr(_main(), "ai_client", None)))
    except Exception:
        return False


def _player_id_now():
    try:
        import move_engine as _me
        return _me.player_id()
    except Exception:
        return None


def _fit_to_speak(conn, cid):
    """Mint a sheet for a soul who has none, so they can hold a conversation.

    Common staff live as LOD placeholders — real souls in the graph with a
    room, a duty and a wisp, but no character sheet until somebody speaks to
    them. Every turn of a scene goes through `fetch_characters`, which
    filters `is_placeholder = false`, so a thin soul is simply NOT THERE when
    the second line comes due. The player's own hail has always minted the
    sheet on demand (and the talk lane checks before it opens); this is the
    same courtesy, at the door every lane must come through.

    False when the realm has no voice to build them with (NO_LLM, llama
    down) — better no scene at all than a scene that dies mid-sentence.
    """
    try:
        from db.idle_engine import _scene_voices_state
    except Exception as exc:
        print(f"[scene] fitness check skipped: {exc}")
        return True
    # NEVER a model call here (bug inbox 20261117-160550): every opener runs
    # in the pump, and an inline sheet held every walk in the keep still. A
    # thin soul's sheet is queued in the BACKGROUND and this scene does not
    # open; the caller takes its own no-scene outcome, and the next asking
    # finds her written.
    try:
        r = conn.execute("MATCH (c:Character {id: $id}) RETURN "
                         "coalesce(c.is_placeholder, false)", {"id": cid})
        thin = bool(r.get_next()[0]) if r.has_next() else False
    except Exception:
        thin = False
    if thin:
        # THE LEDGER DECIDES: a soul the graph still holds thin cannot speak,
        # whatever any build claimed (the on-demand build bails out silently
        # for a soul with no LOCATED_IN anchor).
        _scene_voices_state(conn, cid, cid)     # queues her sheet (or says it failed)
        return False
    return True


def _bystanders(conn, locations, room, a_cid, b_cid, *more_cids):
    """Who ELSE stands in this room — the ears an unwhispered word reaches.

    Nobody ever told the speaking model who was standing there, so a soul
    asked another for their bed in front of a handmaid exactly as if the room
    were empty. This is the room's other ears, as {"cid", "name"} pairs.

    The PLAYER is not one of them. He is a separate concept everywhere in
    this module — `player_id`, `_player_sees`, `_hear` — and what he
    hears is decided by the channel, not by a line in somebody's prompt.

    `locations` is the live room map the pump already carries; with none to
    read, the room is reported empty rather than guessed at.
    """
    if not locations or not room:
        return []
    pid = None
    try:
        import move_engine as _me
        pid = _me.player_id()
    except Exception:
        pid = None
    _cast = {a_cid, b_cid, *more_cids}
    ids = [cid for cid, where in locations.items()
           if where == room and cid not in _cast and cid != pid]
    if not ids:
        return []
    out = []
    try:
        r = conn.execute("MATCH (c:Character) WHERE c.id IN $ids "
                         "RETURN c.id, c.name", {"ids": ids})
        while r.has_next():
            row = r.get_next()
            if row[0] and row[1]:
                out.append({"cid": row[0], "name": row[1]})
    except Exception as exc:
        print(f"[scene] the room's other ears went uncounted: {exc}")
        return []
    return out


def _join_names(names):
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _awake_others_in_room(conn, room_id, scene_cids, locations, now_min, player_id=None):
    """Awake souls in room_id outside scene_cids, as [{'cid': ..., 'name': ...}].
    Deterministic sorting by (name, cid). Placeholders count; sleepers do not."""
    if not room_id or not locations or conn is None:
        return []
    scene_set = set(scene_cids or ())
    others = [cid for cid, rm in locations.items()
              if rm == room_id and cid not in scene_set]
    if not others:
        return []
    hour = (int(now_min) % 1440) // 60
    from db import drama_engine
    day_key = drama_engine.date_of_abs(int(now_min)).isoformat()
    from db.household_generator import role_key_of
    from db import idle_engine

    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.name, c.roles, coalesce(c.is_dead, false)",
            {"ids": others})
        rows = []
        while res.has_next():
            rows.append(res.get_next())
    except Exception as exc:
        print(f"[scene] awake bystanders check skipped: {exc}")
        return []

    awake = []
    found_cids = set()
    for cid, name, roles, is_dead in rows:
        found_cids.add(cid)
        if is_dead:
            continue
        roles = roles or []
        is_player = ("Player" in roles) or (player_id and cid == player_id)
        if is_player:
            awake.append({"cid": cid, "name": name or "the lord"})
            continue
        try:
            rkey = role_key_of(list(roles))
        except Exception:
            rkey = None
        member = {"cid": cid, "role_key": rkey}
        if not idle_engine._is_asleep(member, hour, day_key):
            awake.append({"cid": cid, "name": name or "someone"})

    if player_id and player_id in others and player_id not in found_cids:
        awake.append({"cid": player_id, "name": "the lord"})
    for cid in others:
        if cid not in found_cids and cid != player_id:
            awake.append({"cid": cid, "name": "someone"})

    awake.sort(key=lambda x: (x["name"], x["cid"]))
    return awake


def _is_room_empty(conn, room_id, scene_cids, locations, now_min, player_id=None):
    """True if no AWAKE soul stands in room_id outside scene_cids.
    Placeholders count; sleepers do not count."""
    return len(_awake_others_in_room(conn, room_id, scene_cids, locations, now_min, player_id)) == 0


def _cancel_queued_waits(*cids, why):
    """The scene queue's hook (idle_engine.cancel_pending). Lazy import: this
    module is imported BY idle_engine. A failure is printed, never swallowed."""
    try:
        from db import idle_engine as _ie_cq
        for c in cids:
            _ie_cq.cancel_pending(c, why)
    except Exception as exc:
        print(f"[scene] queued-wait cancel skipped: {exc}")


def open_scene(conn, fort_id, a, b, room, now_min, opening=None, reason="",
               tone=None, locations=None, premise=None, max_turns=None,
               no_meet=False, masks=(), no_date=False,
               tell_deed=None, tell_from=None, recruit_ctx=None,
               threshold_rooms=None, question_ctx=None):
    """Begin a conversation between two souls. False if the keep is already busy.

    `a` is the one who sought it out — the mover. `b` answers. `tone` names
    a SCENE_TONES entry ('talk' | 'meet' | 'confront') that sets the turn
    budget and each side's directive; None is the old free scene. A pair
    with an active romance arc is dressed as a DATE regardless — the date's
    own directives and full length outrank any tone.

    `locations` is the live room map, and it is what lets the scene know who
    ELSE is standing there (see _bystanders). Passed None, the scene opens
    believing the room holds only the two of them.

    A BITE'S SCENE (vampires V9, idle_engine._bite_scene) passes three more:
    `premise` {cid: directive} — each side's scene-stable directive, the
    outcome it opens on (no date dressing, no tone); `max_turns` — its own
    short budget; `no_meet` — the two do NOT meet by it (no HAS_MET while it
    runs: acquaintance.bar_meeting, lifted at close); and `masks`
    [(viewer, subject)] — a victim who could not tell the biter sees them
    masked (name_knowledge.mask_identity, tag "scene": knows_name answers
    no, so the label maps below and every prompt door mask them; lifted when
    the NEXT scene opens, after this one's close has written its memories).

    `no_date` (a witness's BURST-IN, deed_witness._confront): never dress
    the scene as a courtship date, however the pair stand - a confrontation
    between two who are courting (or wed) is a quarrel, not an evening.

    `recruit_ctx` (Epic C2 part 2, tone 'recruit'): the plot_recruit context of a
    conspirator sounding another out. The scene is private, bars lovers, is never
    dressed as a date, and the asked soul alone is offered the `answer_plot` act
    (deed_menu reads `sess.recruit_ctx`); close() hands the talk to
    plot_recruit.close_recruit_scene.

    `threshold_rooms` (bf1107b P4, user 11-07: "page answers, opens a parley
    with a person at the door. They talk."): the two rooms flanking ONE
    doorway - a talk across an open door, its speakers in different rooms by
    design. `room` stays the first of them and is never overwritten; the cast
    counts as together while each stands in one of the two; the lord hears it
    from either room; nobody may join it; neither speaker walks off in it.
    door_engine's door_talk stage is the only caller.

    Also False when either of them is too thin to speak — see _fit_to_speak.
    That check belongs HERE, before the slot is claimed: a scene opened with
    a placeholder spoke its seeded opening and then died on its very next
    line with "one of them is gone", which is how a lady who crossed the
    room to have it out with her own lady-in-waiting got exactly one
    sentence out and no reckoning.
    """
    global _scene
    from parley_session import NpcParley, claim_background, release_background

    # THE MINOR FENCE (2026-10-04) — the backstop under idle_engine._execute,
    # which refuses a romantic intent at a child before any soul is sent
    # anywhere: a ROMANTIC scene (a proposition) never opens between a pair
    # with a minor — or a soul of unknown age — in it, whoever sought whom
    # and however the scene was reached (the hunt that ends in one, the
    # voiced `_propose_intimacy`). First of all: before `_fit_to_speak` mints
    # a sheet for either soul and before the slot is claimed, so nothing is
    # built and nothing held. The caller reads False as "the keep is busy"
    # and defers; the plain line below is the evidence the backstop fired.
    # (A courtship DATE is dressed by romance_engine.date_open, which asks
    # the same question and dresses nothing for a barred pair.)
    if tone in ROMANTIC_TONES or tone == "recruit" or recruit_ctx:
        try:
            from db import contact_engine as _ce_mf
            if tone in ROMANTIC_TONES:
                _scene_barred = _ce_mf.romance_barred(conn, a["cid"], b["cid"])
            else:
                # a plot is no business of a child's, nor of a soul of unknown age
                from db import ages as _ages_mf
                _ages_r = _ce_mf.ages_of(conn, (a["cid"], b["cid"]))
                _scene_barred = any(_ages_r.get(c) is None or _ages_mf.is_minor(_ages_r.get(c))
                                    for c in (a["cid"], b["cid"]))
        except Exception as exc:
            print(f"[scene] minor fence failed closed: {exc}")
            _scene_barred = True
        if _scene_barred:
            print(f"[scene] {tone} between {a.get('name') or a['cid']} and "
                  f"{b.get('name') or b['cid']} refused: a minor (or an "
                  f"unknown age) is party to it — no scene opened")
            return False

    for who in (a, b):
        if not _fit_to_speak(conn, who["cid"]):
            print(f"[scene] {who.get('name') or who['cid']} has no sheet to "
                  f"speak from — no scene opened")
            return False

    sess = NpcParley([a["cid"], b["cid"]])
    # A proposition may end in bed and still make no lover: the reckoning
    # honours this bar whatever its verdict says (only a date makes lovers).
    # A flirt goes "no further than talk and a touch this hour" (its own
    # directive), so it cannot make lovers either (orchestrator, 2026-10-06).
    sess.bar_lover = (tone in ("proposition", "flirt", "recruit", "question"))
    sess.recruit_ctx = dict(recruit_ctx) if recruit_ctx else None
    if not claim_background(sess):
        return False   # the keep already holds a conversation; the caller defers

    # A SHAKEDOWN (Epic C7): the in-person demand from `a` to `b` goes OPEN as the talk opens, and
    # rides on the session (deed_menu offers the pressed soul its comply / refuse acts from it).
    # Only now, past the claim: a keep that was busy must not have flipped the demand.
    bm_rec = None
    try:
        from db import blackmail as _bm_open
        bm_rec = _bm_open.activate_scene_demand(conn, a["cid"], b["cid"], now_min)
    except Exception as exc:
        print(f"[scene] blackmail demand not activated: {exc}")
    sess.blackmail_put = dict(bm_rec) if bm_rec else None
    if tone == "blackmail" and not bm_rec:
        release_background(sess)       # no demand stands between them: there is no shakedown to hold
        return False

    # The last bite scene's masks end as this one begins (see the docstring);
    # this one's bars and masks, if it is a bite's, go on before any label.
    try:
        from db import name_knowledge as _nk_open
        _nk_open.unmask("scene")
        for _viewer, _subject in masks or ():
            _nk_open.mask_identity(_viewer, _subject, tag="scene")
    except Exception as exc:
        print(f"[scene] identity masks skipped: {exc}")
    if no_meet:
        try:
            from db import acquaintance as _acq_open
            _acq_open.bar_meeting(a["cid"], b["cid"], tag="scene")
        except Exception as exc:
            print(f"[scene] meeting bar skipped: {exc}")

    # A DATE is a scene wearing romance: if this pair has an active arc, the
    # romance engine dresses it — courter/courtee roles and the asymmetric
    # directives each speaker's prompt will carry for the whole scene.
    date = None
    if tone not in ("proposition", "recruit", "blackmail", "question") and not premise and not no_date \
            and not recruit_ctx and not question_ctx:
        # A proposition is NOT a date, even between a courting pair: a date
        # sets out to make a lover as well as bed them, a proposition only
        # asks for the bed. The arc keeps its own dates on its own clock.
        try:
            from db import romance_engine
            date = romance_engine.date_open(conn, a, b, now_min,
                                            locations=locations,
                                            fort_id=fort_id, room=room)
        except Exception as exc:
            print(f"[scene] romance dressing skipped: {exc}")

    tone_spec = None if date else SCENE_TONES.get(tone)
    # THE LENGTH RULE FOLLOWS THE TONE: main.run_dialogue_generation reads
    # `sess.scene_tone` for the background lane's "A SCENE, NOT A SPEECH" line
    # (LENGTH_RULES). A date is its own; a scene with no tone (a bite's, a
    # handoff) leaves it None and reads today's text.
    sess.scene_tone = "date" if date else (tone if tone_spec else None)

    # Labels wear the viewer's knowledge (follow-ups F3): the transcript
    # keeps true names, but what each side READS over a line is only what
    # they know — a stranger's words are signed by what the eye sees.
    labels = {}
    try:
        labels = _label_maps(conn, a, b)
    except Exception as exc:
        print(f"[scene] labels unmasked: {exc}")
    sess.label_maps = labels

    _tone_extra = ({a["cid"]: tone_spec["mover"],
                    b["cid"]: tone_spec["other"]} if tone_spec
                   else {k: v for k, v in (premise or {}).items()
                         if k in (a["cid"], b["cid"]) and v})
    if bm_rec and tone == "blackmail" and tone_spec:
        # the mover names THIS secret and THIS price (a slot whose text is empty drops its sentence)
        try:
            from db import blackmail as _bm_dir
            _dl = _bm_dir.deed_line(conn, a["cid"], bm_rec["deed_id"])
            _pl = _bm_dir.demand_line(conn, bm_rec, a["cid"])
            _mv = tone_spec["mover"]
            if not _dl:
                _mv = _mv.replace(" because you know a thing they would have kept hidden: {deed_line}", "")
            if not _pl:
                _mv = _mv.replace(" You mean to put a price on your silence - {demand_line}.", "")
            _tone_extra[a["cid"]] = _mv.replace("{deed_line}", _dl).replace("{demand_line}", _pl)
        except Exception as exc:
            print(f"[scene] blackmail directive not filled: {exc}")
    if question_ctx and tone == "question":
        try:        # the investigator's directive (ddx); the soul asked gets none - only his testimony block
            import dialogue_dynamic_ext as _ddx_q
            import justice_api as _ja_q
            from db import deeds as _dd_q, justice_engine as _je_q
            _qc = _je_q.case_of(conn, question_ctx["case_id"]) or {}
            _tone_extra[a["cid"]] = _ddx_q.fill(
                _ddx_q.DYN_QUESTION_SCENE_ASKER, matter=_ja_q.matter_of(_qc.get("crime") or ""),
                name=_dd_q.viewer_namer(conn, a["cid"])(b["cid"]) or "them",
                topic_words=_ddx_q.DYN_QUESTION_TOPIC_WORDS.get(question_ctx["topic"], ""))
            sess.question_ctx = question_ctx
        except Exception as exc:
            print(f"[scene] question directive skipped: {exc}")
    if recruit_ctx and not date:
        # what the plot adds is APPENDED to the tone's directive, never over it
        try:
            from db import plot_recruit as _pr_open
            for _c, _d in _pr_open.recruit_scene_directives(conn, recruit_ctx).items():
                if _c in (a["cid"], b["cid"]) and _d:
                    _tone_extra[_c] = (_tone_extra[_c] + "\n\n" + _d) if _tone_extra.get(_c) else _d
        except Exception as exc:
            print(f"[scene] recruit directives skipped: {exc}")
    _scene = {
        "sess": sess,
        "fort": fort_id,
        "a": a, "b": b,               # a sought b out
        "room": room,
        "opened_min": now_min,
        "last_now_min": now_min,
        "turns": {a["cid"]: 0, b["cid"]: 0},
        "max_turns": (int(max_turns) if max_turns
                      else tone_spec["turns"] if tone_spec
                      else DATE_TURNS_EACH if date
                      else MAX_TURNS_EACH),
        "last_speaker": None,
        "opening": opening,
        "reason": reason,
        "tone": (tone if tone_spec else None),
        "tone_extra": _tone_extra,
        "recruit_ctx": dict(recruit_ctx) if recruit_ctx else None,
        "question_ctx": dict(question_ctx) if question_ctx else None,
        "blackmail_id": (bm_rec["id"] if bm_rec else None),
        "lines": [],                  # the exchange in speaking order, for the ear
        # WHO SAID EACH ONE. The ear used to infer this by ALTERNATION —
        # a, b, a, b… from the mover — which is only true if every turn
        # produces a line. It does not: a turn whose speech comes back empty
        # increments the speaker and appends NOTHING, and from that point on
        # every remaining line in the transcript is credited to the wrong
        # soul. Reported from play, with the box open: a handmaid's "At once,
        # m'lady" showing under her lady's name. The speaker is recorded, not
        # deduced.
        "line_by": [],                # per line: the cid who actually spoke it
        "line_low": [],               # per line: was it spoken under a whisper?
        # PER LINE: WAS THE LORD STANDING HERE WHEN IT WAS SAID. The room's
        # copy of a talk is replayed whole on every refresh, so walking in on
        # a conversation handed him ten lines he was never in the room for.
        # Stamped at birth from `_player_sees`; the panel shows only the true
        # ones unless the debug toggle is on.
        "line_heard": [],
        # The same flag against `sess.history`, which is a DIFFERENT list:
        # it also carries the player's own lines and stage directions, and
        # resolve_turn grows it for turns whose speech npc_scene then drops.
        "hist_heard": [],
        # The room's other ears at the moment it opened — recomputed every
        # turn in `advance`, because people walk in and out of a talk.
        "bystanders": _bystanders(conn, locations, room, a["cid"], b["cid"]),
        "real_lines": 0,              # GENERATED lines only — what makes it count
        "labels": labels,             # per-viewer transcript labels (F3)
        "date": date,                 # romance dressing, or None
        # (No gate on the lord's clock: a line comes when the pipeline brings
        # it, watched or not - see "THERE IS NO GATE" above.)
        # PER LINE: is it a stage direction the scene FILED (a wordless
        # turn's beat, the walk's narration) rather than something a soul
        # said? Lazily padded - a missing flag means a spoken line.
        "line_stage": [],
        # THE WALK (module docstring): a pending proposal {by, to, name,
        # turn}, and the walk under way {leader, follower, to, name, from,
        # ticks}. Both None until a soul asks for one.
        "proposal": None,
        "walk": None,
        "walks": 0,                   # walks this talk has begun
        # THE CAST BEYOND THE PAIR (phase 4, module docstring). `joiners` are the
        # souls who stepped in, `left` those who walked out of it (and may not
        # come back), `join_next` the joiners owed the floor, `join_openings`
        # what each will say first. `spoke_seq` is the rotation's own record
        # (who spoke least recently speaks next); `line_ears` runs beside
        # `lines` - who stood in the room outside the talk for each one.
        "key": f"{a['cid']}|{b['cid']}",
        "joiners": [],
        "left": [],
        "left_names": {},
        "join_next": [],
        "join_openings": {},
        "spoke_seq": {},
        "seq": 0,
        "line_ears": [],
        "tell_deed": tell_deed,
        "tell_from": tell_from,
        "threshold": (tuple(r for r in threshold_rooms if r)
                      if threshold_rooms else None),
    }
    if _scene["threshold"]:
        # bf1107b P4: deed_menu (main.build_deed_menu reads sess.across_door)
        # keeps the partner across the threshold out of any hold.
        sess.across_door = "open"
    # Towns B4: in a town street the opening's ears are the street's earshot,
    # not the whole town (the opening's told deed reaches these).
    try:
        _street_town(conn, _scene)
        _scene["bystanders"] = _street_ears(conn, _scene, _scene["bystanders"], locations)
    except Exception as exc:
        print(f"[scene] street earshot at the opening skipped: {exc}")
    if (tone in ("proposition", "recruit", "blackmail") or tell_deed) and _scene.get("bystanders"):
        _ensure_whisper_proximity(conn, _scene, a["cid"], b["cid"], now_min, locations)
    # A scene that claims a soul ends any wait she held in the scene queue
    # (idle_engine.cancel_pending): both chairs. A queued scene's own drain
    # lifts its record BEFORE it calls here, so that one is not cut twice.
    _cancel_queued_waits(a["cid"], b["cid"], why="she was drawn into a scene")
    print(f"[scene] {a['name']} falls into talk with {b['name']} "
          f"in {room}"
          + (f" — date {date['n']} of their courtship" if date else "")
          + (f" [{tone}]" if tone_spec else "")
          + (f" ({reason})" if reason else ""))
    try:
        from db.idle_engine import _log_lane
        _log_lane("scene", a["cid"], a["name"],
                  f"falls into talk with {b['name']}"
                  + (f" [{tone}]" if tone_spec else "")
                  + (" — a courtship date" if date else ""),
                  now_min, target=b["name"], applied="scene:open")
    except Exception:
        pass
    return True


def handoff_parley_to_npc_scene(conn, fort_id, remaining_cids, room_id, now_min, history_lines=None):
    """Handoff a multi-person parley when the player walks away to an active background NPC scene."""
    global _scene
    from parley_session import NpcParley, claim_background
    if not remaining_cids or len(remaining_cids) < 2:
        return False
    
    # Resolve character metadata for remaining NPCs
    roster_info = []
    for cid in remaining_cids:
        r = conn.execute("MATCH (c:Character {id: $cid}) RETURN c.name", {"cid": cid})
        if r.has_next():
            roster_info.append({"cid": cid, "name": r.get_next()[0]})
    if len(roster_info) < 2:
        return False

    a, b = roster_info[0], roster_info[1]
    sess = NpcParley([c["cid"] for c in roster_info])
    if not claim_background(sess):
        return False

    # Seed history if provided. The scene's own transcript (`sess.history`)
    # keeps the WHOLE parley — the continuation prompt and the close's memory
    # want full context. The ROOM's replayable copy keeps only what these
    # souls actually SAID: the parley transcript also carries the player's
    # lines and stage directions (`*X approaches, seeking a word.*`), and
    # seeding those untagged let the alternation fallback credit line 0 to
    # roster[0] — the client then bubbled the caption over his head as
    # speech. `line_by`/`line_low` are seeded in lockstep with `lines`:
    # left empty, the first generated line's zip in room_exchange truncated
    # the whole seeded transcript out of the room's ear.
    _name_to_cid = {c["name"]: c["cid"] for c in roster_info}
    _seed_lines, _seed_by = [], []
    if history_lines:
        for item in history_lines:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                # CARRIED, not said now: `carry` keeps the parley line's own
                # stamp (db/when.py) — a bare append would stamp it NOW.
                from db import when as _when
                sess.history.append(
                    (item[0], _when.carry(item[1])
                     if isinstance(item[1], str) else item[1]))
                _spk = _name_to_cid.get(item[0])
                if _spk is None:
                    continue   # the player, or a soul gone: not room-replayable
                _t = (item[1] or "").strip()
                if _t.startswith("*") and _t.endswith("*") and '"' not in _t:
                    continue   # stage direction, not speech
                _seed_lines.append(item[1])
                _seed_by.append(_spk)

    labels = {}
    try:
        labels = _label_maps_for(conn, roster_info[:MAX_SCENE_SPEAKERS])
    except Exception:
        pass
    sess.label_maps = labels

    _scene = {
        "sess": sess,
        "fort": fort_id,
        "a": a, "b": b,
        # A TABLE OF MORE THAN TWO TALKS ON, ALL OF THEM (phase 4): up to
        # MAX_SCENE_SPEAKERS speak; the rest stay in `sess.members`, listening.
        "joiners": roster_info[2:MAX_SCENE_SPEAKERS],
        "key": f"{a['cid']}|{b['cid']}",
        "left": [], "left_names": {}, "join_next": [], "join_openings": {},
        "spoke_seq": {}, "seq": 0,
        "line_ears": [[] for _ in _seed_lines],
        "room": room_id,
        "opened_min": now_min,
        "last_now_min": now_min,
        "turns": {c["cid"]: 0 for c in roster_info},
        "max_turns": MAX_TURNS_EACH,
        "last_speaker": None,
        "opening": None,
        "reason": "player walked away",
        "tone": "talk",
        "tone_extra": {},
        "lines": list(_seed_lines),
        "line_by": list(_seed_by),
        "line_low": [False] * len(_seed_lines),
        # SEEDED FROM THE LORD'S OWN PARLEY: he stood in every word of it.
        "line_heard": [True] * len(_seed_lines),
        "hist_heard": [True] * len(sess.history),
        "real_lines": len(sess.history),
        "labels": labels,
        "date": None,
    }
    try:
        _street_town(conn, _scene)
    except Exception:
        pass
    print(f"[scene] Multi-person parley handed off to background NPC scene for {', '.join(c['name'] for c in roster_info)} in {room_id}")
    return True


# HOW A TALK ENDED (SPEC_WAVE4 W4.2, G#18): close(reason) reads its own reason,
# the pattern _close_fallback_consent already uses. INTERRUPTED - a third soul, a
# walk-off, a removal, an error or a lever - releases the members' holds AT ONCE
# (no hour abed). It never touches the conception roll: every coupling end rolls
# once, interrupted or not (user U2, 12-02). A LORD HANDOVER is interrupted too,
# but the members' other holds stand into HIS parley, whose close ends them.
# A reason in neither set is an OWN END (today's behaviour), logged once.
# Every literal npc_scene.close(...) must be in one of these
# (npc_pair_hold_probe (l) scans the backend for them).
LORD_HANDOVER_CLOSES = frozenset({"the lord stepped into their talk",
                                  "the lord joined them"})
INTERRUPTED_CLOSES = LORD_HANDOVER_CLOSES | frozenset({
    "the lord called one of them away", "called away by the lord's page",
    "one of them was taken away to the cells", "a witness bursts in",
    "they parted", "one of them is gone", "they set out to warn",
    "the council sits", "the council rose", "succeeded to the seat",
    "something went wrong", "dev sweep",
    "scenario: closed by the test lever"})
OWN_END_CLOSES = frozenset({
    "said their fill", "the hour grew late", "they took their leave",
    "no voice to speak with", "the words would not come", "ended"})
OWN_END_PREFIXES = ("the walk to ",)
ABED_HOUR_MIN = 60          # the hour a talk that went to bed leaves the pair
_UNCLASSIFIED_SEEN = set()


def _interrupted(reason):
    """True when `reason` is the world cutting the talk off (INTERRUPTED_CLOSES)."""
    if reason in INTERRUPTED_CLOSES:
        return True
    if (reason not in OWN_END_CLOSES and not str(reason).startswith(OWN_END_PREFIXES)
            and reason not in _UNCLASSIFIED_SEEN):
        _UNCLASSIFIED_SEEN.add(reason)
        print(f"[scene] unclassified close reason {reason!r}: read as the talk's own end")
    return False


def _abed_hour(conn, cids, room, t0, fort=None):
    """THE HOUR ABED (W4.2, G#1): a talk that went to bed - a proposition or a
    date, voiced or not (W4.5) - keeps its souls an hour. Each gets
    next_after >= t0 + ABED_HOUR_MIN and a venue_hold on the room, so neither
    the castle pass nor a town's rota moves them (idle_engine.venue_held);
    `private` marks the hour as theirs. That mark is what a reader asks (W4.7),
    never _held_poses alone: close_couplings has already ENDED a coupling's hold
    (end_pose), so a coupled pair has no hold during the hour while a same-sex
    pair keeps its intimate one. Their holds end, and they dress, when the hour
    is up (release_pair_holds_at -> idle_engine._pay_pair_releases)."""
    from db import idle_engine as ie
    due = int(t0) + ABED_HOUR_MIN
    hold = {"room": room, "private": True}
    if fort and conn is not None:
        try:
            from db import street_crowd as _scw_ab
            if _scw_ab.is_town(conn, fort):
                hold["town"] = fort          # venue_held's key for a town's rota
        except Exception as exc:
            print(f"[scene] the hour abed's town unread: {exc}")
    for c in cids:
        n = ie._note(c)
        n["next_after"] = max(int(n.get("next_after") or 0), due)
        n["venue_hold"] = dict(hold)
    ie.release_pair_holds_at(cids, due)


def _release_member(conn, cid, now_min, why, player_id=None, rolled=None,
                    skip_partners=(), skip_redress=()):
    """`cid` leaves a talk: she lets go of every soul she holds (either store),
    through handshake.release_pair - the soul's own let-go, so a coupling ends
    as release's law says (a withdraw unless the man chose; one roll, U2). A
    hold with the LORD is not the scene's to end (his parley's let-go owns it).
    Whoever is left holding nothing dresses (redress_if_bare refuses a soul
    still held, the player, and sleepers). -> the partners let go of."""
    from db import idle_engine as ie
    from db import handshake as hs
    partners = [p for p in ((ie.pose_of(cid) or {}).get("partners") or [])
                if p != cid]
    partners += [p for p in ie.walking_holds_of(cid) if p not in partners]
    done = []
    for p in partners:
        if not p or (player_id and p == player_id) or p in skip_partners:
            continue
        try:
            if hs.release_pair(conn, cid, p, now_min,
                               player_id=player_id, rolled=rolled):
                done.append(p)
        except Exception as exc:
            print(f"[scene] {cid} did not let go of {p} ({why}): {exc}")
    # W4-fix (A6/C4): always dress `cid` and any released partners (excluding
    # `skip_redress`, e.g. an abed pair entering their hour), even when `done`
    # is empty because parley_turn / [let_go] / dungeon already popped the hold.
    to_dress = [c for c in [cid] + done if c not in skip_redress]
    if to_dress and conn is not None:
        try:
            from db import dressing as _dr_rm
            _dr_rm.redress_many(conn, to_dress)
        except Exception:
            pass
    return done


def _close_fallback_consent(sc, reason, conn=None):
    """close()'s mechanical consent (see the comment at its call): only where no model can
    answer for the souls."""
    _consent_due = False
    # user 11-08: the dice answer only where no model can; with a model up a talk that closes
    # early or times out couples nobody (consent is a soul's own answer in the talk).
    if (reason in ("said their fill", "the hour grew late") and not sc.get("consent_settled")
            and not _model_up()):
        try:
            _consent_due = bool(
                sc.get("consent_asked")
                or (_job is not None and _job.sc is sc and getattr(_job, "consent", False))
                or (not sc.get("walk") and all(
                    int(sc["turns"].get(w["cid"], 0)) >= int(sc.get("max_turns") or MAX_TURNS_EACH)
                    for w in members(sc))))
        except Exception:
            _consent_due = False
    if _consent_due:
        try:
            _m_c = _main()
            _cn = conn if conn is not None else getattr(_m_c, "conn", None)
            if _cn is not None:
                _budget_consent(_cn, sc, getattr(_m_c, "character_locations", None) or {},
                                _player_id_now(),
                                int(sc.get("last_now_min") or sc["opened_min"]))
        except Exception as exc:
            print(f"[scene] the consent fallback at close failed: {exc}")


def close(reason="ended", conn=None):
    """The talk is over. Now it has to COUNT.

    Two things happen to every conversation the player has, and they must happen
    to this one too, or a scene is just noise the world forgets:

      1. THE RECKONING settles the account — the referee reads the transcript and
         moves opinion, trust, fear, attraction, esteem between them. Without it a
         courtship could run four dates and leave both hearts exactly where they
         started.
      2. THEY REMEMBER IT. Each of them writes their own subjective memory of what
         was said, the way an NPC does when they walk out of the lord's parley.

    A DATE closes with a third thing FIRST: the romance verdict reads the
    transcript, moves the arc (another date, lovers, or an ending), and hands
    back an ending narration — which joins the transcript and both memories —
    plus the forced opinion/attraction stakes the reckoning must honour.
    """
    global _scene, _last_interrupted
    from parley_session import release_background
    if not _scene:
        return
    sc, sess = _scene, _scene["sess"]
    _lines_cl = sc.get("lines") or []
    _first_spoken = next((ln for i, ln in enumerate(_lines_cl) if not _stage_flags(sc, len(_lines_cl))[i]), None)
    if (_interrupted(reason) or reason in LORD_HANDOVER_CLOSES) and _first_spoken:
        _last_interrupted = {"room": sc.get("room"), "cids": set(member_cids(sc)), "line": _first_spoken, "at_min": int(sc.get("last_now_min") or sc.get("opened_min") or 0)}
    elif _last_interrupted and _last_interrupted.get("room") == sc.get("room"):
        _last_interrupted = None
    print(f"[scene] {sc['a']['name']} and {sc['b']['name']}: {reason} "
          f"({len(sess.history)} lines)")
    if sc.get("door_play"):
        # bf1107b P4: the talk at the door is over, however it ended - the
        # page's report to the lord is made of what the caller said in it.
        try:
            from db import door_engine as _de_cl
            _de_cl.on_door_scene_closed(sc, reason)
        except Exception as exc:
            print(f"[scene] door play not told the talk ended: {exc}")
    # bf1107b P3: a CONSENT still in flight when the talk ends for its own reasons
    # ("said their fill", "the hour grew late") is decided by the old mechanical rule
    # NOW - the pair must not be left uncoupled by a close that merely beat the model.
    # NEVER when the lord joined or called one away, "they parted", or one is gone:
    # that is the world cutting the scene off, and nobody is coupled.
    # bf1107b review r2 (Argon, consent_timeout_skips_mechanical_fallback): a consent job
    # that TIMED OUT was dropped (drop_job: _job is None), and a talk can time out between
    # its last line and the consent request - so the test is the scene's own record
    # (asked / budget spent), not only a live job; `consent_settled` stops a second run.
    _close_fallback_consent(sc, reason, conn)
    # A line still being generated for this talk is moot now (the conductor).
    if _job is not None and _job.sc is sc:
        drop_job(f"the talk closed - {reason}")
    # A WALK THE TALK STARTED DIES WITH THE TALK. Closed mid-route (the lord
    # stepped in, an errand called one away, the route failed), the souls'
    # goto lanes would otherwise walk on to a room nobody is waiting in - one
    # of them perhaps straight out of the lord's own parley.
    if sc.get("walk"):
        for _wc in (sc["walk"].get("leader"), sc["walk"].get("follower")):
            _drop_walk_goto(None, _wc, int(sc.get("last_now_min") or 0),
                            arrived=False)
        sc["walk"] = None
    sc["proposal"] = None
    # A WATCHED TALK ENDS OUT LOUD (2026-09-10; now by the pulse, phase 3). A
    # scene that ran out of turns under the lord's eyes used to close in
    # silence: the panel kept its 'Join the parley' button and the click came
    # back 409. If he had heard any of it - a bubble with a Join button is up
    # over somebody's head - the pulse is told the exchange is over, and the
    # client takes the button away.
    _note_talk_over(sc)
    try:
        from db.idle_engine import _log_lane
        _log_lane("scene", sc["a"]["cid"], sc["a"]["name"],
                  f"the talk with {sc['b']['name']} ends — {reason} "
                  f"({len(sess.history)} lines)",
                  int(sc.get("last_now_min") or sc["opened_min"]),
                  target=sc["b"]["name"], applied="scene:close")
    except Exception:
        pass

    m = _main()
    # Only a scene with at least one GENERATED line counts (follow-ups F1):
    # a seeded opening answered by silence taught nobody anything, and a
    # voiceless run of fallback lines is nobody's words — resolve_turn
    # appended those to the history, so the history's length cannot be the
    # gate. No reckoning, no memories, no familiarity minutes.
    if m is not None and int(sc.get("real_lines") or 0) >= 1:
        force_edges = None
        if sc.get("date"):
            try:
                from db import romance_engine
                conn = getattr(m, "conn", None)
                res = romance_engine.close_date(
                    conn, getattr(m, "ai_client", None), sc["date"], sess,
                    now_abs_min(conn)) if conn is not None else None
                if res:
                    # The ending is part of what happened: the referee reads
                    # it, and both of them will remember how it ended.
                    tail = ("The evening's end", res["narration"])
                    sess.history.append(tail)
                    for who in (sc["a"], sc["b"]):
                        sess.witnessed.setdefault(who["cid"], []).append(tail)
                    # Narration, not a spoken line, and no room census is at
                    # hand on this path: it is nothing he stood and heard.
                    _top_up_heard(sc, "hist_heard", len(sess.history), False)
            except Exception as exc:
                print(f"[scene] the date went unjudged: {exc}")
        try:
            m.fire_reckoning(tag="reckoning/scene", sess=sess,
                             force_edges=force_edges)
        except Exception as exc:
            print(f"[scene] the reckoning was skipped: {exc}")
        # A memory is SUBJECTIVE (F3): each carries the talk away under the
        # labels THEY know — refreshed once more here, so a name given
        # mid-scene is remembered as the name, not the coat.
        if sc.get("labels"):
            try:
                conn2 = getattr(m, "conn", None)
                if conn2 is not None:
                    sc["labels"] = _label_maps_for(conn2, members(sc))
            except Exception:
                pass
        for who in members(sc):
            _remember_talk(sc, who, member_cids(sc))

    # A SHAKEDOWN OVERHEARD (Epic C7): a demand put aloud with ears in the room is itself a deed
    # (extorted); each ear that caught a line not spoken low learns it. An unanswered demand stays
    # OPEN (ruling c7.0 A) - the close settles nothing.
    # calm-tide RELEASE: a confrontation had out, win or lose, lets the one who
    # came to have it out breathe again (affect.comfort 'release', once a day).
    if sc.get("tone") == "confront" and int(sc.get("real_lines") or 0) >= 1:
        _rconn = conn if conn is not None else getattr(m, "conn", None)
        if _rconn is not None:
            try:
                from db import affect as _aff_rel
                _aff_rel.comfort(_rconn, (sc.get("a") or {}).get("cid"), "release", grudge=True)
            except Exception as exc:
                print(f"[scene] confront release skipped: {exc}")
    if sc.get("blackmail_id") and int(sc.get("real_lines") or 0) >= 1:
        _bconn = conn if conn is not None else getattr(m, "conn", None)
        if _bconn is not None:
            try:
                from db import blackmail as _bm_close
                _brec = _bm_close.get_demand(_bconn, sc["blackmail_id"])
                if _brec:
                    _bmem = {sc["a"]["cid"], sc["b"]["cid"]}
                    _bpid = ""
                    try:
                        from db import word as _word_bm
                        _bpid = str(_word_bm._player(_bconn) or "")
                    except Exception:
                        pass
                    _ears = []
                    _bl, _blow = sc.get("lines") or (), sc.get("line_low") or ()
                    _bst, _bhr, _bea = sc.get("line_stage") or (), sc.get("line_heard") or (), sc.get("line_ears") or ()
                    for _i in range(len(_bl)):
                        if (_bst[_i] if _i < len(_bst) else False) or (_blow[_i] if _i < len(_blow) else False):
                            continue
                        for _raw in ((_bea[_i] if _i < len(_bea) else ()) or ()):
                            _c = str(_raw.get("cid") if isinstance(_raw, dict) else _raw or "")
                            if _c and _c not in _bmem and _c not in _ears:
                                _ears.append(_c)
                        if _bpid and _bpid not in _bmem and (_bhr[_i] if _i < len(_bhr) else False) \
                                and _bpid not in _ears:
                            _ears.append(_bpid)
                    if _ears:
                        _bm_close.record_extorted(_bconn, _brec, learners=_ears,
                                                  now_min=int(sc.get("last_now_min") or sc["opened_min"]))
            except Exception as exc:
                print(f"[scene] the overheard demand was not recorded: {exc}")

    # A RECRUITMENT TALK (Epic C2 part 2): the asked soul's answer was already
    # committed by its own `answer_plot` act (apply_recruit_answer); here the
    # earshot leak runs and a talk that came to no answer is a refusal. A talk
    # cut off before a word is spoken spends nothing (defer_unspent_recruit).
    if sc.get("recruit_ctx"):
        _rconn = conn if conn is not None else getattr(m, "conn", None)
        if _rconn is not None:
            try:
                from db import plot_recruit as _pr_close
                _rnow = int(sc.get("last_now_min") or sc["opened_min"])
                # settled only once the ASKED soul has had a turn (its own
                # answer_plot act lands in it); the recruiter's sounding-out
                # line alone puts nothing to anyone, so it spends nothing.
                if (int(sc.get("real_lines") or 0) >= 1
                        and int((sc.get("turns") or {}).get(
                            str(sc["recruit_ctx"].get("asked_id") or ""), 0)) >= 1):
                    _pr_close.close_recruit_scene(
                        _rconn, sc["recruit_ctx"], _rnow, voiced=True,
                        room_id=sc.get("room") or "", lines=sc.get("lines") or (),
                        line_low=sc.get("line_low") or (), line_ears=sc.get("line_ears") or (),
                        line_heard=sc.get("line_heard") or (), line_stage=sc.get("line_stage") or (),
                        locations=getattr(m, "character_locations", None) if m else None)
                else:
                    _pr_close.defer_unspent_recruit(_rconn, sc["recruit_ctx"], _rnow)
            except Exception as exc:
                print(f"[scene] the recruitment talk went unsettled: {exc}")

    # A DATE THAT CLOSED BEFORE ITS FIRST REAL LINE (10-06). The block above is
    # gated on a generated line, and close_date lives inside it - so a date
    # that closed with none (the keep's voice gone, a walk that failed, the
    # lord stepping in on the opening) never told the arc anything, and the
    # arc stayed due the very next pulse. No verdict and no date spent: the
    # meeting merely did not happen, and the arc tries again in a few hours.
    if sc.get("date") and not (m is not None
                               and int(sc.get("real_lines") or 0) >= 1):
        _defer_unspent_date(m, sc, "closed before a word was spoken")

    # A proposition that ended in bed keeps them there: an accepted intimacy
    # deed (be_intimate or lie_together) marks bed_rolled_with at settle
    # (db/handshake.py), and an hour off the league is the occupation the old
    # instant branch promised. Settle owns the rest — Frustrated, the intimacy
    # stamp, and making them lovers (db/lovers.py).
    # A COUPLING the scene closes on ends as a FINISH: the child roll, once
    # per pair per talk (db/bind_gate.close_couplings). It marks
    # bed_rolled_with too, so the hour abed below follows it.
    # W4.2: EVERY member's couplings (a joiner's too), and an INTERRUPTED close
    # rolls exactly as an own end does - once (user U2, 12-02).
    _interrupted_cl = _interrupted(reason)
    _cids_all = member_cids(sc)
    _closed_couplings = []
    try:
        from db import bind_gate as _bg_sc
        _closed_couplings = _bg_sc.close_couplings(
            getattr(_main(), "conn", None),
            _cids_all,
            rolled=sess.bed_rolled_with, why="scene closed")
        for _d in _closed_couplings:
            print(f"[scene] {_d.get('line')}")
    except Exception as exc:
        print(f"[scene] the coupling's end went unrolled: {exc}")
    # THE HOUR ABED (W4.2, G#1: a date that went to bed is kept too, not only a
    # proposition) - unless the world cut the talk off or a walk failed (W4-fix
    # C4: OWN_END_PREFIXES "the walk to ..." must not strand a pair bare for an
    # hour): then the holds end and they dress at once below.
    # W4-fix (A5/N5): compute `_abed_cids` from who actually coupled / was
    # intimate (splitting any "a|b" key and reading closed couplings), never
    # unconditionally sc["a"]/sc["b"] in a 3+ person scene.
    _abed_set = set()
    for _entry in (sess.bed_rolled_with or ()):
        for _part in str(_entry).split("|"):
            if _part:
                _abed_set.add(_part)
    for _d_cl in _closed_couplings:
        _abed_set.update(_d_cl.get("partners") or ())
    if len(_abed_set) == 1 and len(_cids_all) == 2:
        _abed_cids = list(_cids_all)
    else:
        _abed_cids = [c for c in _cids_all if c in _abed_set]
    _abed = (bool(sess.bed_rolled_with)
             and len(_abed_cids) >= 2
             and not _interrupted_cl
             and not str(reason).startswith(OWN_END_PREFIXES))
    _t0_rel = int(sc.get("last_now_min") or sc["opened_min"])
    if _abed:
        try:
            _abed_hour(getattr(m, "conn", None), _abed_cids, sc.get("room"),
                       _t0_rel, fort=sc.get("fort"))
            print(f"[scene] {sc['a']['name']} and {sc['b']['name']} lie "
                  f"together — an hour to themselves")
        except Exception as exc:
            print(f"[scene] the hour after went unkept: {exc}")
    # LAW 7 (plans/walk-together.md, user 2026-10-11): the talk that ends
    # releases EVERY hold of the pair - arm-in-arm, hand in hand, an embrace
    # (a hold without a talk would move, or stand, unasked). AT ONCE, unless
    # the talk left them abed: then the hold lasts the hour the proposition
    # gave them (`next_after = t0 + 60` above) and the pulse ends it when that
    # hour is up (idle_engine._pay_pair_releases). Couplings finished first.
    # W4.2: every MEMBER's holds among the cast (a joiner's hand-hold too). A
    # LORD HANDOVER releases nothing and sets no timer: the holds left (never a
    # coupling - close_couplings ended it above) stand into his parley, and
    # his talk's close ends them.
    # W4-fix (A4/N3 + A5/N5): release through `_release_member` so non-member
    # holds never outlive a scene close, and in an abed 3+ scene release/dress
    # non-abed members without touching or redressing the abed pair.
    try:
        _conn_rel = getattr(m, "conn", None)
        _pid_rel = _player_id_now()
        if _abed:
            _abed_id_set = set(_abed_cids)
            for _c_r in [c for c in _cids_all if c not in _abed_id_set]:
                _release_member(_conn_rel, _c_r, _t0_rel, reason,
                                player_id=_pid_rel,
                                rolled=sess.bed_rolled_with,
                                skip_redress=_abed_id_set)
            for _c_a in _abed_cids:
                _release_member(_conn_rel, _c_a, _t0_rel, reason,
                                player_id=_pid_rel,
                                rolled=sess.bed_rolled_with,
                                skip_partners=_abed_id_set,
                                skip_redress=_abed_id_set)
        elif reason not in LORD_HANDOVER_CLOSES:
            for _c_r in _cids_all:
                _release_member(_conn_rel, _c_r, _t0_rel, reason,
                                player_id=_pid_rel,
                                rolled=sess.bed_rolled_with)
    except Exception as exc:
        print(f"[scene] the pair's holds went unreleased: {exc}")
    if _abed and m is not None:
        # THE PRIVATE HOUR (room lighting, WP-NPCLIGHT): a talk that went to
        # bed — a proposition or a date — puts one light out, if nobody else
        # awake is there to see. No event list reaches a close, so a beat the
        # lord would see waits for the next pass (lamplighter keeps it).
        try:
            from db import lamplighter as _ll_bed
            _ll_bed.private_moment(
                getattr(m, "conn", None), sc.get("room"),
                list(_abed_cids),
                locations=getattr(m, "character_locations", None))
        except Exception as exc:
            print(f"[scene] the private light went unkept: {exc}")

    # The talk cost them their turn (scene hardening M4): both walk away on
    # a short cooldown — back-to-back scenes must not chain-lock the one
    # background slot — and their next decision waits a breath in real time
    # so the LTM summary of THIS talk lands before it is read.
    for who in members(sc):
        _cool_down(sc, who)
    if int(sc.get("real_lines") or 0) >= 1 and reason not in LORD_HANDOVER_CLOSES:
        _record_scene_last_parley(sc, members(sc), reason)

    # A bite's scene (V9) barred the two from meeting while it ran; the bar
    # ends with the talk. Its identity masks stay until the next scene opens
    # (the memories above may still be writing under them).
    try:
        from db import acquaintance as _acq_close
        _acq_close.lift_meeting_bars("scene")
    except Exception:
        pass
    release_background(sess)
    _scene = None


def _defer_unspent_date(m, sc, why):
    """A date scene that counted for nothing: the arc waits DATE_RETRY_MIN
    (romance_engine.defer_arc_id). Never raises into a close."""
    try:
        from db import romance_engine
        conn = getattr(m, "conn", None) if m is not None else None
        if conn is None:
            return False
        done = romance_engine.defer_arc_id(
            conn, sc["date"]["arc_id"], now_abs_min(conn),
            romance_engine.DATE_RETRY_MIN)
        if done:
            print(f"[romance] {sc['a']['name']} and {sc['b']['name']}: the date "
                  f"{why} - no date spent, it waits "
                  f"{romance_engine.DATE_RETRY_MIN // 60}h")
        return done
    except Exception as exc:
        print(f"[scene] the unspent date went undeferred: {exc}")
        return False


def close_for_exit(reason="the realm slept"):
    """THE REALM IS CLOSING (quit, restart, world switch): settle what the live
    scene's BOOKKEEPING owes and let the rest go. `_scene` is memory-only, so
    a quit mid-date lost the date entirely and the arc re-ran the same date
    number after the reload.

    This is NOT close(): close() asks the referee for a verdict, runs the
    reckoning and spawns every soul's memory - all LLM-bound, none of which a
    quit may wait for (world_manager's exit budget is ~10 s) and none of which
    could finish before the connection closes. So:

      * a date with REAL lines is settled by romance_engine.close_date with NO
        model (the fallback verdict: 'mixed', undecided - the date is spent and
        the next one set a day or two out; the love bar is fed). The FINAL
        meeting is the exception: with no model its fallback is a dice roll on
        a transcript nobody read, and a final answer is not decided on that -
        it is deferred like a date that never began, and runs again.
      * a date with no real line is deferred (no verdict, no date spent).
      * the reckoning, the memories and the transcript's ending are SKIPPED,
        logged. Whatever was said is lost to memory - exactly as it was before
        this hook existed, but the arc now knows where it stands.

    Returns a short string saying what was done (for the log and the probe).

    W4.2 (R-W4 #2): FIRST of all, before the "no scene" guard, every pair's
    hour abed is paid (released, dressed) - close() has already set `_scene`
    to None during that hour, so a payment after the guard would never run in
    the case it exists for. The lord's own company is spared: scene_company
    saves and restores the holds of souls all in his parley (or him)."""
    global _scene
    try:
        _m_ex = _main()
        _c_ex = getattr(_m_ex, "conn", None) if _m_ex is not None else None
        if _c_ex is not None:
            from db import idle_engine as _ie_ex
            _keep_ex = (set(getattr(_m_ex, "active_parley_members", None) or ())
                        | {_player_id_now()})
            _paid = _ie_ex.pay_pair_releases_now(_c_ex, now_abs_min(_c_ex),
                                                  keep=_keep_ex)
            if _paid:
                print(f"[scene] {_paid} hour(s) abed paid on the way out")
    except Exception as exc:
        print(f"[scene] the hours abed went unpaid on exit: {exc}")
    sc = _scene
    if not sc:
        return "no scene"
    sess = sc["sess"]
    done = "closed"
    m = _main()
    conn = getattr(m, "conn", None) if m is not None else None
    now = None
    try:
        if conn is not None:
            now = now_abs_min(conn)
        date = sc.get("date")
        if sc.get("recruit_ctx") and conn is not None:
            # never an LLM or a mechanical verdict on the way out: unspent
            from db import plot_recruit as _pr_exit
            _pr_exit.defer_unspent_recruit(conn, sc["recruit_ctx"], int(now or 0))
            done = "recruitment deferred"
        if date and conn is not None:
            from db import romance_engine
            real = int(sc.get("real_lines") or 0)
            if (real >= 1 and not date.get("last")
                    and len(sess.history) >= romance_engine.DATE_MIN_LINES):
                res = romance_engine.close_date(conn, None, date, sess, now)
                done = ("date settled (no model)" if res
                        else "date not counted")
            else:
                _defer_unspent_date(
                    m, sc, "was cut short by the realm closing"
                    + (" (the last meeting is never settled unread)"
                       if real >= 1 and date.get("last") else ""))
                done = "date deferred"
    except Exception as exc:
        print(f"[scene] the exit settle failed: {exc}")
        done = "settle failed"
    # W4-fix (A3/N2+C2, user U2): AFTER the date/recruit block (which must
    # still see live intimacy first) and BEFORE release_background: close live
    # couplings once (one roll), then release every member's holds and dress
    # them through _release_member.
    _cids_ex = member_cids(sc)
    _now_ex = int(now or 0)
    if conn is not None:
        try:
            from db import bind_gate as _bg_ex
            _bg_ex.close_couplings(
                conn, _cids_ex, now_min=_now_ex,
                rolled=sess.bed_rolled_with, why=reason)
        except Exception as exc:
            print(f"[scene] the live coupling went unrolled on exit: {exc}")
    try:
        _pid_ex = _player_id_now()
        _keep_sc = (set(getattr(m, "active_parley_members", None) or ())
                    | ({_pid_ex} if _pid_ex else set()))
        for _c_ex in _cids_ex:
            if _c_ex in _keep_sc:
                continue
            _release_member(conn, _c_ex, _now_ex, reason,
                            player_id=_pid_ex, rolled=sess.bed_rolled_with)
    except Exception as exc:
        print(f"[scene] the live talk's holds went unreleased on exit: {exc}")
    print(f"[scene] {sc['a']['name']} and {sc['b']['name']}: {reason} "
          f"({len(sess.history)} lines) - {done}; the reckoning and the "
          f"memories are skipped on exit")
    try:
        from parley_session import release_background
        release_background(sess)
    except Exception:
        pass
    _scene = None
    return done


def now_abs_min(conn):
    from db import drama_engine as de
    return de.now_abs(conn)


def _heard_flags(sc, key, n):
    """The heard flags for a list of length `n` — MISSING MEANS HEARD.

    `line_heard`/`hist_heard` are stamped in lockstep with `lines` and
    `sess.history`, but a reader must never let a short list TRUNCATE the
    transcript: that is exactly the bug the seed comment in `open_scene`
    records against `line_by`/`line_low`, where an empty parallel list zipped
    the whole seeded exchange out of the room's ear. A scene object born
    before these flags existed has none at all, and every line of it counts
    as something the lord heard.
    """
    got = [bool(x) for x in (sc.get(key) or ())][:n]
    if len(got) < n:
        got.extend([True] * (n - len(got)))
    return got


def _top_up_heard(sc, key, n, seen):
    """Stamp `seen` on every heard flag still missing below length `n`.

    Used where the appends are NOT ours to count: `resolve_turn` grows
    `sess.history` itself, and npc_scene may then drop the line it produced
    (an echo, fallback speech, a scene closed under it) — so the flags are
    measured against the history's real length rather than appended beside
    a line that may never arrive.
    """
    lst = sc.setdefault(key, [])
    if len(lst) < n:
        lst.extend([bool(seen)] * (n - len(lst)))


def _top_up_hist(sc, seen, player_id):
    """`_top_up_heard` for `hist_heard`, and WHO HEARD each new history line
    stamped onto it (bug 20261120-223122; Neon found e8a14197 incomplete: the
    scene's own lines carried heard=None, so a soul who joined later read an
    earlier whisper word for word). Spoken: the cast, the room's other ears
    (`bystanders`, recomputed this turn) and the lord when he is there
    (`seen`). Whispered: the cast alone hear it; the rest saw it said
    (`in_room`) and get the veil and the deeds (db/when.seen_as). Stamped in
    place - the history's length and order, which `hist_heard`/`real_lines`
    index, are untouched."""
    sess = sc["sess"]
    hist = sess.history
    start = len(sc.get("hist_heard") or ())
    _top_up_heard(sc, "hist_heard", len(hist), seen)
    try:
        from db import when as _when_s
        cast = set(member_cids(sc)) | set(getattr(sess, "members", None) or ())
        ears = {w["cid"] for w in (sc.get("bystanders") or ()) if w.get("cid")}
        ears.discard(player_id)
        room = cast | ears | ({player_id} if (seen and player_id) else set())
        for i in range(max(0, start), len(hist)):
            item = hist[i]
            if not isinstance(item, (tuple, list)) or len(item) < 2 \
                    or not isinstance(item[1], str) \
                    or _when_s.heard_of(item[1]) is not None:
                continue
            t = item[1]
            low = _when_s.voice_of(t) == "whisper"
            new = _when_s.Said(t, _when_s.stamp_of(t), heard=(cast if low else room),
                               in_room=(room if low else None))
            hist[i] = ((item[0], new) + tuple(item[2:]) if isinstance(item, tuple)
                       else [item[0], new] + list(item[2:]))
    except Exception as exc:
        print(f"[scene] history audience unstamped: {exc}")


def scene_rooms(sc):
    """The rooms a talk is heard from: its own room - and, for a talk across
    one doorway (bf1107b P4, open_scene's threshold_rooms), both flanking
    rooms; for an open-air town plaza room (e.g. Market Ground), also its
    enclosing town street."""
    if not sc:
        return set()
    th = sc.get("threshold")
    out = (set(th) | {sc.get("room")}) if th else {sc.get("room")}
    rm = sc.get("room")
    if rm and not th:
        tg = _STREET_TOWN.get(rm)
        if tg is None:
            try:
                import move_engine as _me_sr
                tg = _me_sr._town_grounds_of(rm) if _me_sr._conn is not None else None
            except Exception:
                tg = None
        if isinstance(tg, str) and tg != rm:
            out.add(tg)
    return out


# HOW FAR A STREET TALK CARRIES (Towns B4, server half). A town scene's room is
# the whole settlement node, so "in the room" meant anywhere in the town: a lord
# 250 m off by the gate was taught every deed, name and line of a talk at the
# docks. In a town street the ear is the distance, the client's own
# STREET_EARSHOT_M (game/src/core/sceneTalk.ts) - keep the two equal. ONE number
# for the NPCs' talk and the lord's own (db/earshot.HEARD_M, PLAN_EARSHOT P1a).
from db.earshot import HEARD_M as STREET_EARSHOT_M  # noqa: E402

_STREET_TOWN = {}          # room id -> town id (str) | False; node types never change
_STREET_MEMO = {"key": None, "spots": {}}   # the plan-placed spots of one clock minute


def _street_town(conn, sc):
    """The outdoor scene whose STREET this talk is spoken in (delegates to
    db/earshot.scene_of; P3.1 one outdoor scope). Any room indoors, a keep's
    courtyard Room, and a talk across a doorway (bf1107b P4, the flanking rooms)
    are heard by the room exactly as before (threshold -> None)."""
    if not sc or sc.get("threshold"):
        return None
    room = sc.get("room")
    if not room or conn is None:
        return None
    hit = _STREET_TOWN.get(room)
    if hit is None:
        try:
            from db import earshot as _ear_st
            res = _ear_st.scene_of(conn, room)
            resolved = res if res else False
        except Exception as exc:
            print(f"[scene] street earshot: the room's kind unread ({exc})")
            return None          # not memoised: asked again next time
        if len(_STREET_TOWN) > 512:
            _STREET_TOWN.clear()
        _STREET_TOWN[room] = resolved
        hit = resolved
    return hit if hit else None


def scene_scope_of(conn, room_id):
    """ONE scene-scope helper (on-foot P1.2b, S2.7): the fort or street town a
    background NPC scene in `room_id` runs under — fort via location_chain
    (keep Room, Structure, or castle grounds), else the street town
    (_street_town: town/village Settlement/Village or estate), else None.
    Used by main.post_parley_leave and parley_turn's hand-off."""
    if not room_id or conn is None:
        return None
    from db import location_chain as _lc_sc
    fort = _lc_sc.fort_of_location(conn, room_id)
    if fort:
        return fort
    return _street_town(conn, {"room": room_id})


def street_spots(conn, town, cids, player_id, locations):
    """(lord (x, z) | None, {cid: (x, z) | None}) - where the street-life
    endpoint (world_api._world_settlement_life_impl) draws the lord and these
    souls on this town's street right now, by the same rules in the same
    order: the lord's muster in its ring at the gate's landing, the lord's
    company (his walkers, whoever rode in with him, the welcoming head) a pace
    from him (`_beside_lord`), a soul on the ground pinned to the moment she
    sat, everyone else where her activity puts her (street_crowd.StreetPlan.
    place by (soul, hour, minute, door_of)). None for a soul the street does
    not draw: not on these grounds, or a thin soul whose schedule has her
    indoors. Not drawn = not placed; the caller fails closed on None.
    ONE spot source (review rev2 Neon/Carbon): the street /life last served
    (db/earshot.spot_map, its talkers' stands laid over it) answers first, for
    an estate and a town street alike - the same map the lord's own earshot, the
    bystanders (_street_ears), _player_sees and meet_first read. Only a town
    whose map is unread falls back to placing the street here by the display
    rules below (no drawing budget there: a soul past it is still where her
    business is)."""
    import world_api as _wa
    import move_engine as _me
    from db import earshot as _ear_sp
    from db import street_crowd as _scw
    from db.generate_on_demand import load_cached_layout
    scene = _ear_sp.scene_of(conn, town) or town
    # (no cached layout: the endpoint still plans on the empty one, and so here)
    layout = load_cached_layout(scene) or {}
    size = layout.get("size", 100)
    locations = locations or {}
    _lk_sp = _me.castle_link(scene)
    lord = None
    if player_id and _ear_sp.on_scene(locations.get(player_id), scene, link=_lk_sp):
        try:
            lord = _wa._lord_spot(scene, layout, size, player_id, conn=conn)
        except Exception as exc:
            print(f"[scene] street earshot: the lord's spot unread ({exc})")
            lord = None
    ids = [c for c in dict.fromkeys(cids or ()) if c]
    out = {c: None for c in ids}
    here = [c for c in ids if c != player_id and _ear_sp.on_scene(locations.get(c), scene, link=_lk_sp)]
    if not here:
        return lord, out
    _is_town = (_scw.node_type(conn, scene) in _scw.TOWN_TYPES
                and layout.get("kind") != "castle_grounds")
    try:
        _sm = _ear_sp.spot_map(conn, scene)
    except Exception as exc:
        print(f"[scene] street earshot: the street's spot map unread ({exc})")
        _sm = None
    if not _is_town or _sm is not None:
        _sm = _sm or {}
        out = {**out, **{c: _sm[c][:2] for c in here if c in _sm}}
        # review Neon diff2 #10: the talkers' stands apply on estates too (the
        # user's own bug was on his keep's bailey), not only on a town street.
        try:
            for c, xz in _stand_pins(scene, {k for k, v in out.items() if v is not None}, conn=conn).items():
                out[c] = xz
        except Exception as exc:
            print(f"[scene] street earshot: the talkers' stands unread ({exc})")
        return lord, out
    date, tmin = _scw.clock(conn)
    hour, minute = (int(tmin) // 60) % 24, int(tmin) % 60
    try:
        import travel_api as _ta_sp
        muster = sorted(_ta_sp.muster_spot_cids(scene))
    except Exception:
        muster = []
    walkers = set()
    ring = []
    talk = []
    keep_ring = set()
    if lord is not None:
        try:
            from db.idle_engine import player_company_cids as _pc_sp
            walkers = set(_pc_sp(player_id))
        except Exception:
            walkers = set()
        guards = set()
        try:
            from db import journey_runtime as _jr_sp
            guards = _jr_sp.lord_company_at(conn, scene, locations=locations, guards_only=True)
        except Exception:
            guards = set()
        _lord_gr = _me.grounds_of(locations.get(player_id))
        _fort_sp = (_lk_sp["fort_id"]
                    if isinstance(_lk_sp, dict) and _lk_sp.get("town_id") == scene
                    else None)

        def _same_ring_gr_sp(loc_):
            if _me.on_grounds(loc_, _lord_gr):
                return True
            if _fort_sp is not None:
                if _lord_gr == scene and loc_ == _fort_sp:
                    return True
                if _lord_gr == _fort_sp and _me.on_grounds(loc_, scene):
                    return True
            return False

        page_sp = set()
        try:
            from db import valet_engine as _ve_sp
            page_sp = {p for p, lord_p in sorted(_ve_sp.serves_pairs(conn).items())
                       if lord_p == player_id
                       and _ve_sp.page_state_word(conn, p) == "attending"
                       and _same_ring_gr_sp(locations.get(p))}
        except Exception:
            page_sp = set()
        ring = sorted(c for c in (walkers | guards | page_sp)
                      if c != player_id and c not in muster
                      and _ear_sp.on_scene(locations.get(c), scene, link=_lk_sp))
        ring_set = set(ring)
        welcome_sp = set()
        try:
            welcome_sp = set(_wa._welcome_head_here(scene, locations))
        except Exception:
            welcome_sp = set()
        parley_sp = set()
        try:
            import mainref as _mr_sp
            _m_sp = _mr_sp.live_main()
            if _m_sp is not None:
                parley_sp = {m for m in (getattr(_m_sp, "active_parley_members", None) or ())
                             if _same_ring_gr_sp(locations.get(m))}
        except Exception:
            parley_sp = set()
        talk = sorted(c for c in (welcome_sp | parley_sp)
                      if c != player_id and c not in muster and c not in ring_set
                      and _ear_sp.on_scene(locations.get(c), scene, link=_lk_sp))
        keep_ring = ring_set | set(talk)
    # OI-777 mirror (1): hidden sneakers (same helpers as world_api /life) get NO spot.
    _sn_ok = True
    _sn_sp = None
    try:
        from db import sneak_state as _sn_sp
        _sn_set = set(_sn_sp.sneaking_now(conn, None))
    except Exception:
        _sn_set, _sn_ok = set(), False

    _wa_same_conn = getattr(_wa, "_conn", None) is conn

    def _is_hidden(c):
        if c in walkers or (c not in _sn_set and _sn_ok):
            return False
        if _wa_same_conn:
            return _wa._sneak_hidden(player_id, c)
        try:
            return bool(_sn_sp and _sn_sp.hidden_from(conn, player_id, c, None))
        except Exception:
            return False

    visible_here = [c for c in here if not _is_hidden(c)]
    for c in visible_here:
        if c in muster:
            _mi = muster.index(c)
            _ma = 0.4 + 2 * math.pi * _mi / len(muster)
            _mr = 3.2 + (_mi % 2) * 1.2
            _lx, _lz = ((layout.get("moat") or {}).get("landing")
                        or (size / 2, size * 0.22))
            out[c] = (_lx + _mr * math.cos(_ma), _lz + _mr * math.sin(_ma))
        elif c in ring:
            out[c] = _wa._beside_lord(lord, ring.index(c))
        elif c in talk:
            out[c] = (_ear_sp.stand_of(scene, c)
                      or _wa._beside_lord(lord, len(ring) + talk.index(c)))
    rest = [c for c in visible_here if out[c] is None and c not in muster and c not in keep_ring]
    if not rest:
        return lord, out
    # OI-777 mirror (2): /life's drawing budget (street_crowd.budget; castle grounds 20)
    # in /life's turn order, so souls past the budget get no spot. Drawn-castle bailey
    # souls hold their own CASTLE_BUDGET separately and never eat the town's budget.
    facts = {}
    on_sc = _ear_sp.on_scene_ids(conn, scene, locations, exclude=player_id, link=_lk_sp)
    town_here = [c for c, loc in on_sc.items() if _me.on_grounds(loc, scene)]
    bailey_here = [c for c, loc in on_sc.items() if not _me.on_grounds(loc, scene)]
    cap = _scw.budget(conn, scene, g_date=date) if _is_town else _scw.CASTLE_BUDGET
    kept_budget = None
    if len(town_here) > cap or len(bailey_here) > _scw.CASTLE_BUDGET:
        try:
            kept_town = set(town_here)
            if len(town_here) > cap:
                r_all = conn.execute(
                    "MATCH (c:Character) WHERE c.id IN $ids AND NOT 'Player' IN c.roles "
                    "AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id, c.roles, coalesce(c.is_placeholder, false)",
                    {"ids": town_here})
                while r_all.has_next():
                    row = r_all.get_next()
                    facts[row[0]] = (row[1], bool(row[2]))
                if _wa_same_conn:
                    met_sp = _wa._met_set()
                elif player_id:
                    met_sp = set()
                    r_met = conn.execute(
                        "MATCH (p:Character {id: $pid})-[:HAS_MET]-(m:Character) "
                        "RETURN DISTINCT m.id",
                        {"pid": str(player_id)})
                    while r_met.has_next():
                        met_sp.add(r_met.get_next()[0])
                else:
                    met_sp = set()
                cast_sp = set()
                pj_sp = set()
                try:
                    from db import town_fair as _tf_sp
                    cast_sp = set(_tf_sp.cast_ids(conn, scene, date)) if date else set()
                except Exception:
                    pass
                try:
                    from db import village_life as _vl_sp
                    if date:
                        cast_sp |= set(_vl_sp.cast_ids(conn, scene, date, int(tmin)))
                except Exception:
                    pass
                try:
                    from db import drama_engine as _de_pj_sp, public_justice as _pj_sp
                    pj_sp = set(_pj_sp.subjects_on(conn, scene, _de_pj_sp.now_abs(conn)))
                except Exception:
                    pass
                talk_sp = street_talkers(scene, conn=conn)
                day_sp = str(date) if date else "day"

                def _turn_key(cid_):
                    roles_, thin_ = facts[cid_]
                    in_plz = locations.get(cid_) not in (None, scene)
                    return (cid_ not in talk_sp,
                            cid_ not in pj_sp,
                            cid_ not in muster and cid_ not in keep_ring,
                            -1 if ("Visiting" in (roles_ or []) or cid_ in cast_sp or in_plz) else
                            0 if cid_ in met_sp else 1 if not thin_ else 2,
                            _scw.order_key(cid_, day_sp, hour), cid_)

                ranked = [c for c in sorted(facts, key=_turn_key)
                          if c not in walkers and not _is_hidden(c)]
                kept_town = set(ranked[:cap])
            kept_bailey = set(bailey_here)
            if len(bailey_here) > _scw.CASTLE_BUDGET:
                r_bl = conn.execute(
                    "MATCH (c:Character) WHERE c.id IN $ids AND NOT 'Player' IN c.roles "
                    "AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id ORDER BY c.id",
                    {"ids": bailey_here})
                bl_ids = []
                while r_bl.has_next():
                    bc = r_bl.get_next()[0]
                    if bc not in walkers and bc not in keep_ring and not _is_hidden(bc):
                        bl_ids.append(bc)
                kept_bailey = set(bl_ids[:_scw.CASTLE_BUDGET])
            kept_budget = kept_town | kept_bailey | walkers | keep_ring
            rest = [c for c in rest if c in kept_budget]
        except Exception as exc:
            print(f"[scene] street earshot: the budget cut skipped ({exc})")
    if not rest:
        return lord, out
    # The plan-placed spots move only with the clock: one minute's answers are
    # kept for the next ask (the opening, the turn and its commit ask in turn).
    key = (scene, str(date), int(tmin))
    if _STREET_MEMO["key"] != key:
        _STREET_MEMO["key"], _STREET_MEMO["spots"] = key, {}
    memo = _STREET_MEMO["spots"]
    todo = [c for c in rest if c not in memo]
    if todo:
        try:
            plan = _scw.plan_for(scene, layout)
            from db.schedule_model import resolve_schedule
            missing_facts = [c for c in todo if c not in facts]
            if missing_facts:
                r = conn.execute(
                    "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.roles, "
                    "coalesce(c.is_placeholder, false)", {"ids": missing_facts})
                while r.has_next():
                    row = r.get_next()
                    facts[row[0]] = (row[1], bool(row[2]))
            try:
                ctx = _scw.street_ctx(conn, scene, todo)
            except Exception:
                ctx = None
            try:
                from db import drama_engine as _de_sp, pose_book as _pb_sp
                book, now_abs = _pb_sp._load(conn), _de_sp.now_abs(conn)
            except Exception:
                _pb_sp, book, now_abs = None, {}, None
            m = _main()
            parley = set(getattr(m, "active_parley_members", None) or []) if m else set()
            for c in todo:
                if c not in facts:
                    memo[c] = None
                    continue
                roles, thin = facts[c]
                try:
                    sched = resolve_schedule(conn, c, roles=roles, ctx=ctx)
                except Exception:
                    sched = None
                _in_plaza = locations.get(c) not in (None, scene)
                if (thin and sched and c not in parley and not _in_plaza
                        and ((sched.get("node") or {}).get("type") == "Structure")):
                    memo[c] = None         # the street does not draw her: indoors
                    continue
                if _in_plaza and sched and sched.get("activity") == "Asleep" and c not in parley:
                    memo[c] = None         # asleep Market Ground soul not drawn at night
                    continue
                act = (sched or {}).get("activity")
                door_of = None if _in_plaza else (sched or {}).get("door_of")
                rec = _pb_sp._live(book, c, now_abs) if _pb_sp is not None else None
                _day_ord = int(now_abs) // 1440 if now_abs is not None else 0
                if (rec and _pb_sp.is_floor_hold(rec)
                        and rec.get("verb") in ("sit", "lie", "kneel")
                        and rec.get("room") == locations.get(c)):
                    _sat_pt = (plan._market_ground(f"{c}|sat|{rec.get('since')}",
                                                   int(rec.get("since") or 0) % 60, False)
                               if _in_plaza and plan.market is not None else None)
                    memo[c] = (_sat_pt if _sat_pt is not None else
                               plan.place(c, "At the market" if _in_plaza else act,
                                          hour, int(rec.get("since") or 0) % 60,
                                          key=f"sat|{rec.get('since')}", drift=False,
                                          door_of=door_of, day_ordinal=_day_ord,
                                          post=(None if _in_plaza else (sched or {}).get("post"))))
                else:
                    _plz_pt = (plan._market_ground(f"{c}|{hour}|market", minute, True)
                               if _in_plaza and plan.market is not None else None)
                    memo[c] = (_plz_pt if _plz_pt is not None else
                               plan.place(c, "At the market" if _in_plaza else act,
                                          hour, minute, door_of=door_of,
                                          day_ordinal=_day_ord,
                                          post=(None if _in_plaza else (sched or {}).get("post"))))
        except Exception as exc:
            print(f"[scene] street earshot: the street's spots unread ({exc})")
            for c in todo:
                memo.setdefault(c, None)
    for c in rest:
        out[c] = memo.get(c)
    # Where the talkers STAND is not where their schedules put them (review
    # Neon 9 / Carbon 7): overlay the live talk's ring and each meeting's stand,
    # as /life draws them (stands_on), for a soul the street draws.
    try:
        _pin_cids = {k for k, v in out.items() if v is not None} | (
            set(cids) & street_talkers(scene, conn=conn))
        for c, xz in _stand_pins(scene, _pin_cids, conn=conn).items():
            out[c] = xz
    except Exception as exc:
        print(f"[scene] street earshot: the talkers' stands unread ({exc})")
    return lord, out


def _within(p, q, radius=STREET_EARSHOT_M):
    """Ground distance test; an unplaced end is never in earshot."""
    if p is None or q is None:
        return False
    return math.hypot(p[0] - q[0], p[1] - q[1]) <= radius


# THE TALKERS COME TOGETHER FIRST (bug inbox 20261120-215148). Outdoors a talk's
# room is the whole street or estate node, and each soul stood where her own
# road hash put her: two NPCs talked across the whole bailey of their keep, and
# the lord, judged per speaker at 22 m, heard only the near one's lines. Now the
# one who decided to talk WALKS OVER to the other (the one sought is at her
# business; the seeker is the one with somewhere to be), the talk opens only
# once she can have got there at a walk, and the pair stand MEET_GAP_M apart -
# the talk's SPOT is the point between them, the one place the lord's hearing is
# judged from. The server is the authority on where they stand: /life draws
# them at `stands_on` (world_api), and the street's spot map follows.
MEET_GAP_M = 1.8          # two people talking, a pace and a bit apart
MEET_WALK_M_S = 1.6       # the street's walking pace (SettlementTier TOWN_WALK)
MEET_ROUTE = 1.25         # a road is longer than the straight line the clock is told
MEET_STALE_S = 30.0       # a walk nobody waits on any more (its queued talk dropped)
_MEETS = {}               # seeker cid -> {b, room, spot, axis, ready_at, seen}
_clock = time.monotonic   # real seconds: the walk is drawn in real time (a probe sets it)


def _ring(spot, axis, cast):
    """{cid: (x, z)} - the cast round `spot`, neighbours MEET_GAP_M apart, the
    first at `axis` (radians); two stand facing across the spot."""
    n = len(cast)
    if n < 2:
        return {c: tuple(spot) for c in cast}
    r = MEET_GAP_M / 2 if n == 2 else MEET_GAP_M / (2 * math.sin(math.pi / n))
    return {c: (spot[0] + r * math.cos(axis + 2 * math.pi * i / n),
                spot[1] + r * math.sin(axis + 2 * math.pi * i / n))
            for i, c in enumerate(cast)}


def meet_first(conn, room, a, b, locations, player_id=None):
    """May `a` open her talk with `b` in `room` NOW? True indoors, at a castle's
    grounds, or when either of them has no place on the street yet (a cold
    street: the stand is pinned at the first drawing, `stands_on`, never a talk
    refused for want of a map). On a street or estate node, False until `a`
    has walked to her stand beside `b`: the first ask starts the walk; every
    later ask (the queue's drain, each pump) reads it. Real time, no cap - a
    walk across a bailey simply takes as long as the walk."""
    town = _street_town(conn, {"room": room})
    if town is None or not a or not b:
        return True
    now = _clock()
    rec = _MEETS.get(a)
    if rec and rec["b"] == b and rec["room"] == room:
        rec["seen"] = now
        # The one she walks to must still be there and free (review Neon 9 /
        # Carbon 7): busy_cids holds her from other errands, but a parley, a
        # scene or a move of the lord's own can still take her. Then the walk
        # is dropped and the talk is not opened on a stale spot.
        taken = set(member_cids(_scene)) if _scene else set()
        # review Neon diff2 #10: she is also gone if she became a seeker herself,
        # is now in the lord's parley, or walked off (> 2 m from where the stand
        # was set) - a talk opened there would be on a stale spot.
        _m_mf = _main()
        _in_parley = set(getattr(_m_mf, "active_parley_members", None) or []) if _m_mf else set()
        _moved = False
        if rec.get("b_at") is not None:
            try:
                _l2, _sp2 = street_spots(conn, town, [b], player_id, locations)
                _nb = _sp2.get(b)
                _moved = (_nb is not None and math.hypot(
                    _nb[0] - rec["b_at"][0], _nb[1] - rec["b_at"][1]) > 2.0)
            except Exception:
                _moved = False
        if (locations.get(b) != room or b in taken or b in _MEETS
                or b in _in_parley or _moved
                or any(r2["b"] == b and a2 != a for a2, r2 in _MEETS.items())):
            _MEETS.pop(a, None)
            return False
        return now >= rec["ready_at"]
    # Never a second meeting on a busy quarry: she is in a meeting, a live talk
    # or the lord's parley already; the queue's drain asks again.
    _m_mf2 = _main()
    if (b in busy_cids(town) or b in street_talkers(town, conn=conn)
            or b in set(getattr(_m_mf2, "active_parley_members", None) or [])):
        return False
    try:
        _l, spots = street_spots(conn, town, [a, b], player_id, locations)
    except Exception as exc:
        print(f"[scene] the meeting's spots unread ({exc}): they talk where they stand")
        spots = {}
    pa, pb = spots.get(a), spots.get(b)
    if pa is None or pb is None:
        _MEETS.pop(a, None)
        return True
    d = math.hypot(pa[0] - pb[0], pa[1] - pb[1])
    axis = math.atan2(pa[1] - pb[1], pa[0] - pb[0]) if d > 1e-6 else 0.0
    half = MEET_GAP_M / 2
    spot = (pb[0] + half * math.cos(axis), pb[1] + half * math.sin(axis))   # b keeps her ground
    walk = max(0.0, d - MEET_GAP_M)
    _MEETS[a] = {"b": b, "room": room, "scene": town, "spot": spot, "axis": axis, "seen": now,
                 "b_at": pb, "stand": _ring(spot, axis, [a, b]), "facing": {a: b, b: a},
                 "ready_at": now + walk * MEET_ROUTE / MEET_WALK_M_S}
    if walk > 0.5:
        print(f"[scene] {a} walks over to {b} ({walk:.0f} m) before they talk")
        try:
            from db.idle_engine import mark_moved as _mm_meet
            _mm_meet()                 # the street repaints: the client walks her over
        except Exception:
            pass
    return walk <= 0.5


def _meet_on_town(rec, town, conn=None):
    if town is None:
        return True
    rm = rec.get("room")
    if rm == town or rec.get("scene") == town or _STREET_TOWN.get(rm) == town:
        return True
    if conn is not None and rm and rm not in _STREET_TOWN:
        return _street_town(conn, {"room": rm}) == town
    return False


def _scene_on_town(sc, town, conn=None):
    if not sc or not town or sc.get("threshold"):
        return False
    if sc.get("room") == town or town in scene_rooms(sc):
        return True
    rm = sc.get("room")
    if not rm:
        return False
    hit = _STREET_TOWN.get(rm)
    if hit is not None:
        return hit == town
    if conn is not None:
        return _street_town(conn, sc) == town
    return False


def busy_cids(town=None):
    """The souls a street meeting holds: each seeker walking over AND the one
    she walks to (she must not set off on an errand of her own meanwhile), on
    `town` when given."""
    out = set()
    for a, rec in _MEETS.items():
        if _meet_on_town(rec, town):
            out.add(a)
            out.add(rec["b"])
    return out


def street_talkers(town, conn=None):
    """Souls in a live talk or an active meeting on `town`: the drawing budget
    keeps them in (world_api), so a talker is never cut while her partner is
    drawn."""
    out = busy_cids(town)
    sc = _scene
    if _scene_on_town(sc, town, conn=conn):
        out |= set(member_cids(sc))
    return out


def _stand_pins(town, have, conn=None):
    """{cid: (x, z)} where the street's talkers stand - a live pinned talk's
    cast round its spot, each active meeting's pair at its stand - for those in
    `have` (the lord's walking company exempt, hand/arm partners included; P3.1).
    The same rings `stands_on` draws /life at."""
    have = set(have or ())
    try:
        from db.idle_engine import player_company_cids as _pc_sp
        _pid_sp = _player_id_now()
        if _pid_sp:
            have -= set(_pc_sp(_pid_sp))
    except Exception:
        pass
    pins = {}
    for a, rec in _MEETS.items():
        if _meet_on_town(rec, town, conn=conn) and a in have and rec["b"] in have:
            pins.update(rec.get("stand") or _ring(rec["spot"], rec["axis"], [a, rec["b"]]))
    sc = _scene
    if _scene_on_town(sc, town, conn=conn) and talk_spot(sc) is not None:
        cast = [c for c in member_cids(sc) if c in have]
        if len(cast) >= 2:
            st = sc.get("stands")
            pins.update({c: st[c] for c in cast} if isinstance(st, dict) and all(c in st for c in cast)
                        else _ring(sc["spot"], sc.get("axis") or 0.0, cast))
    return pins


def talk_facings(town, conn=None):
    """{cid: partner_cid} mutual facing pairs for active outdoor meets and live talk."""
    out = {k: v for a, r in _MEETS.items() if _meet_on_town(r, town, conn=conn)
           for k, v in ((a, r["b"]), (r["b"], a))}
    sc = _scene
    if _scene_on_town(sc, town, conn=conn):
        if isinstance(sc.get("facing"), dict):
            out.update(sc["facing"])
        else:
            cast = [c for c in member_cids(sc) if c]
            for i, c in enumerate(cast):
                if len(cast) >= 2:
                    out[c] = cast[(i + len(cast) // 2) % len(cast)]
    return out


def pin_meet(a, b):
    """The talk `a` sought with `b` has opened: its spot is the meeting's."""
    rec = _MEETS.pop(a, None)
    sc = _scene
    if sc and rec and rec["b"] == b and sc.get("room") == rec["room"]:
        sc["spot"], sc["axis"], sc["spot_room"] = rec["spot"], rec["axis"], rec["room"]
        if rec.get("stand"):
            sc["stands"] = dict(rec["stand"])
        if rec.get("facing"):
            sc["facing"] = dict(rec["facing"])


def stands_on(conn, town, people):
    """Move /life's people (its FINAL x, z - after the estate frame and the
    hamlet; before the earshot's spot map) to where the street's talkers stand:
    a live talk's cast round its spot, a seeker at her stand while she walks
    over (the client walks her there) and the one she seeks held at hers. Each
    pinned talker gets `face: [x, z]` (meet pair: each other; ring cast: the
    spot; P3.1). A talk with no spot yet (opened on a cold street, handed on
    from the lord's parley) is pinned here, at the point between its first two
    as drawn. Returns the cids moved."""
    by = {p.get("id"): p for p in people or () if p.get("id")}
    pins = {}
    faces = {}
    face_cids = {}
    now = _clock()
    try:
        from db.idle_engine import active_waiters as _aw_st
        waiting = _aw_st()
    except Exception:
        waiting = set()
    company = set()
    try:
        from db.idle_engine import player_company_cids as _pc_st
        _pid_st = _player_id_now()
        if _pid_st:
            company = set(_pc_st(_pid_st))
    except Exception:
        company = set()

    def _walks(c):
        p_ = by.get(c)
        return c in company or bool(p_ and (p_.get("following_you") or p_.get("leading_you")))

    for a, rec in list(_MEETS.items()):
        if a not in waiting and now - rec["seen"] > MEET_STALE_S:
            _MEETS.pop(a, None)        # nobody waits on this walk any more (her talk was dropped)
        elif (_meet_on_town(rec, town, conn=conn)
              and a in by and rec["b"] in by
              and not _walks(a) and not _walks(rec["b"])):
            pair = _ring(rec["spot"], rec["axis"], [a, rec["b"]])
            pins.update(pair)
            pa, pb = pair[a], pair[rec["b"]]
            faces[a] = [float(pb[0]), float(pb[1])]
            faces[rec["b"]] = [float(pa[0]), float(pa[1])]
            face_cids[a], face_cids[rec["b"]] = rec["b"], a
    sc = _scene
    if _scene_on_town(sc, town, conn=conn):
        cast = [c for c in member_cids(sc) if c in by and not _walks(c)]
        if talk_spot(sc) is None and len(cast) >= 2:
            p0, p1 = by[cast[0]], by[cast[1]]
            sc["spot"] = ((p0["x"] + p1["x"]) / 2, (p0["z"] + p1["z"]) / 2)
            sc["axis"] = math.atan2(p0["z"] - p1["z"], p0["x"] - p1["x"])
            sc["spot_room"] = sc.get("room")
        if talk_spot(sc) is not None and len(cast) >= 2:
            ring_pts = _ring(sc["spot"], sc.get("axis") or 0.0, cast)
            pins.update(ring_pts)
            sc["stands"] = dict(ring_pts)
            _sp_f = [float(sc["spot"][0]), float(sc["spot"][1])]
            _fc = {}
            for i, c in enumerate(cast):
                faces[c] = list(_sp_f)
                partner = cast[(i + len(cast) // 2) % len(cast)]
                face_cids[c] = partner
                _fc[c] = partner
            sc["facing"] = _fc
    moved = set()
    for c, (x, z) in pins.items():
        p = by[c]
        if c in company or p.get("following_you") or p.get("leading_you"):
            continue                   # the lord's company walks with him (hand/arm included)
        p["x"], p["z"] = x, z
        if c in faces:
            p["face"] = faces[c]
        if c in face_cids:
            p["facing_cid"] = face_cids[c]
        moved.add(c)
    return moved


def talk_spot(sc=None):
    """The point a live outdoor talk is heard from, or None (not pinned yet, or
    pinned on another node: a talk that walked on is pinned again where it is)."""
    sc = _scene if sc is None else sc
    if not sc or sc.get("spot") is None or sc.get("spot_room") != sc.get("room"):
        return None
    return tuple(sc["spot"])


def _player_sees(locations, player_id, conn=None, speakers=None):
    """Is the lord standing where he hears this? In the room where it is
    happening - and, in a TOWN STREET (`_street_town`), within
    STREET_EARSHOT_M of a speaker (`speakers`: the cids whose voice counts,
    default the whole cast), by the positions the street draws
    (`street_spots`). An unknown position on either end is NOT heard: what he
    learns from a talk (hist_heard and Said.heard, the deed told, the names,
    the pulse's bubbles) is only ever what he could hear."""
    if not _scene or not player_id:
        return False
    # bf1107b P4: a talk across a doorway is seen from either flanking room.
    if locations.get(player_id) not in scene_rooms(_scene):
        return False
    if conn is None:
        conn = getattr(_main(), "conn", None)
    town = _street_town(conn, _scene)
    if town is None:
        return True
    # bug inbox 20261120-215148: ONE test for the whole talk, never per speaker -
    # at 21 m from one talker and 23 m from the other he heard half a talk. Judged
    # at the talk's spot (`talk_spot`, where the pair stand); a talk not yet
    # pinned is heard when any of its cast is in earshot. A speaker the street
    # does not place is still never heard (fail closed: she is not out here).
    cast = [c for c in member_cids(_scene) if c]
    who = [c for c in (speakers or cast) if c]
    lord, spots = street_spots(conn, town, list(dict.fromkeys(who + cast)),
                               player_id, locations)
    if lord is None or any(spots.get(c) is None for c in (speakers or ())):
        return False
    spot = talk_spot(_scene)
    if spot is not None:
        return _within(lord, spot)
    return any(_within(lord, spots.get(c)) for c in cast or who)


def _player_parleying_with_them():
    """Is the player already in a parley containing BOTH of them? Then it is not
    our scene at all — it is theirs, and the banter loop owns it."""
    m = _main()
    in_parley = set(getattr(m, "active_parley_members", None) or []) if m else set()
    if not in_parley or not _scene:
        return False
    return set(member_cids(_scene)) <= in_parley


def _label_maps(conn, a, b):
    """What each side may CALL the other (follow-ups F3) — only MASKED
    entries are kept, {viewer_cid: {other_true_name: eye_label}}, so a
    known pair costs nothing downstream. KNOWS_NAME alone decides: names
    travel by gossip and by introduction (name_knowledge's own doctrine),
    and the scene's first turn mints HAS_MET — a met-gate would unmask a
    meet scene from its second line."""
    return _label_maps_for(conn, [a, b])


def _label_maps_for(conn, cast):
    """`_label_maps` for a cast of any size (phase 4): every member's view of
    every other, {viewer_cid: {other_true_name: eye_label}}, masked entries
    only. For two it is exactly the pair's two directed lookups."""
    from db import name_knowledge as _nk
    out = {}
    rows = {}
    for viewer in cast:
        for subject in cast:
            if subject["cid"] == viewer["cid"]:
                continue
            try:
                if _nk.knows_name(conn, viewer["cid"], subject["cid"]):
                    continue
                if subject["cid"] not in rows:
                    r = conn.execute(
                        "MATCH (c:Character {id: $id}) RETURN c.roles, c.gender, "
                        "coalesce(c.is_noble, false)", {"id": subject["cid"]})
                    rows[subject["cid"]] = r.get_next() if r.has_next() else None
                row = rows[subject["cid"]]
                out.setdefault(viewer["cid"], {})[subject["name"]] = \
                    _nk.stranger_descriptor(
                        (row[0] if row else None) or [],
                        gender=(row[1] if row else None),
                        is_noble=bool(row[2]) if row else False)
            except Exception:
                continue
    return out


# ---------------------------------------------------------------------------
# Stage directions the scene FILES, and the walk (module docstring)
# ---------------------------------------------------------------------------

def _stage_flags(sc, n):
    """Per line: was it a stage direction the scene filed (a wordless turn's
    beat, the walk's narration)? MISSING MEANS SPOKEN - a list that is short,
    or absent on a scene born before it existed, never turns a line into a
    stage direction (the mirror of `_heard_flags`, whose missing means heard)."""
    got = [bool(x) for x in (sc.get("line_stage") or ())][:n]
    if len(got) < n:
        got.extend([False] * (n - len(got)))
    return got


def _file_stage_line(sc, by, text, low, seen):
    """File one stage-direction line beside the spoken ones, every parallel
    list in lockstep (room_exchange zips `lines` with `line_low`: a short list
    would truncate the transcript)."""
    sc["lines"].append(text)
    sc.setdefault("line_by", []).append(by)
    sc.setdefault("line_low", []).append(bool(low))
    sc.setdefault("line_heard", []).append(bool(seen))
    _file_ears(sc)
    st = sc.setdefault("line_stage", [])
    n = len(sc["lines"])
    del st[n:]
    st.extend([False] * (n - 1 - len(st)))
    st.append(True)


def _last_spoken(sc):
    """The last line a soul actually SAID - the echo guard compares against
    this, never against a filed stage direction (a speech that merely
    mentions the courtyard is not an echo of 'they come into the courtyard')."""
    lines = sc.get("lines") or []
    stage = _stage_flags(sc, len(lines))
    for i in range(len(lines) - 1, -1, -1):
        if not stage[i]:
            return lines[i]
    return None


def _beat_line(turn):
    """A turn's beat as a stage-direction line (`*...*`, nothing spoken in it
    - db/when.is_stage_direction's own test), or ''."""
    b = " ".join(str(turn.get("action") or "").replace("*", " ").split())
    b = b.replace('"', "'")
    return f"*{b}*" if b else ""


def _lord_name(conn, who, player_id):
    """How the LORD'S eyes name this soul - a stranger is a described figure
    (the same met-gate room_exchange masks the box's header with)."""
    if conn is None or not player_id:
        return who["name"]
    try:
        from db.idle_engine import _seeker_shown_name
        return _seeker_shown_name(conn, who["cid"], who["name"], player_id)
    except Exception:
        return who["name"]


# ---------------------------------------------------------------------------
# The cast: who speaks, who heard what, joining and leaving (phase 4)
# ---------------------------------------------------------------------------

def _file_ears(sc):
    """File, for the line just appended to `sc["lines"]`, who stood in the room
    OUTSIDE the talk (`sc["bystanders"]`, recomputed every turn). In lockstep
    with `lines`: earlier gaps are padded with nobody, a stale tail is cut. A
    line spoken LOW is filed with its onlookers all the same - they saw the
    lean-in; `line_low` decides they get only the veil."""
    n = len(sc["lines"])
    ears = sc.setdefault("line_ears", [])
    del ears[n - 1:]
    ears.extend([[] for _ in range(n - 1 - len(ears))])
    ears.append([w["cid"] for w in (sc.get("bystanders") or ())
                 if w.get("cid")])


def _note_spoke(sc, cid):
    """`cid` has taken a turn: the rotation's own record (whoever spoke LEAST
    recently speaks next), the floor's last holder, and a joiner's owed first
    turn discharged."""
    sc["seq"] = int(sc.get("seq") or 0) + 1
    sc.setdefault("spoke_seq", {})[cid] = sc["seq"]
    sc["last_speaker"] = cid
    jn = sc.get("join_next")
    if jn and cid in jn:
        jn.remove(cid)
    (sc.get("join_openings") or {}).pop(cid, None)


def _pick_speaker(sc, max_turns):
    """Whose line is next, as (speaker, addressed) - or (None, None) when every
    member is out of turns.

    A joiner owed her first line speaks before anyone. Otherwise the floor goes
    to whoever has spoken LEAST recently among those with lines left, and never
    to the one who just spoke unless nobody else can. With two in the cast this
    is the old alternation - the mover opens, an out-of-turns soul hands the
    floor on, and it comes back to the last holder only when the other has
    nothing left. `addressed` is whom the speaker answers: the last holder of
    the floor, else the next in the cast."""
    cast = members(sc)
    turns = sc.get("turns") or {}
    able = [m for m in cast if int(turns.get(m["cid"], 0)) < max_turns]
    if not able:
        return None, None
    last = sc.get("last_speaker")
    order = list(sc.get("join_next") or ())
    owed = [m for m in able if m["cid"] in order]
    if owed:
        speaker = min(owed, key=lambda m: order.index(m["cid"]))
    else:
        pool = [m for m in able if m["cid"] != last] or able
        seq = sc.get("spoke_seq") or {}
        speaker = min(pool, key=lambda m: (seq.get(m["cid"], -1),
                                           cast.index(m)))
    addressed = (next((m for m in cast if m["cid"] == last
                       and m["cid"] != speaker["cid"]), None)
                 or next(m for m in cast if m["cid"] != speaker["cid"]))
    return speaker, addressed


def _names_of(sc):
    """{cid: true name} for everyone who has been in the talk, leavers too."""
    out = dict(sc.get("left_names") or {})
    for m in members(sc):
        out[m["cid"]] = m["name"]
    return out


def _ears_now(conn, sc, locations):
    """Everyone in the scene's room outside its cast (`_bystanders`) - in a
    TOWN STREET (`_street_town`, Towns B4) only those the street draws within
    STREET_EARSHOT_M of one of the cast: the room there is the whole town, and
    a soul across it hears no word (an unplaced soul is no ear)."""
    ids = member_cids(sc)
    out, seen = [], set()
    # bf1107b P4: a threshold talk is overheard from both flanking rooms.
    for r in sorted(r for r in scene_rooms(sc) if r):
        for b in _bystanders(conn, locations, r, ids[0], ids[1], *ids[2:]):
            if b["cid"] not in seen:
                seen.add(b["cid"])
                out.append(b)
    return _street_ears(conn, sc, out, locations)


def _street_ears(conn, sc, ears, locations):
    """`ears` (`_bystanders` rows) cut to the street's earshot when `sc` is a
    TOWN STREET talk (Towns B4): only a soul the street draws within
    STREET_EARSHOT_M of one of the cast. Any other talk: `ears` unchanged."""
    town = _street_town(conn, sc) if ears else None
    if town is None:
        return ears
    ids = member_cids(sc)
    try:
        # ONE spot source: street_spots reads the street /life last served (db/earshot.py,
        # the talkers' stands laid over it), as _player_sees and meet_first do (review rev2).
        _lord_sp, spots = street_spots(
            conn, town, list(ids) + [b["cid"] for b in ears],
            _player_id_now(), locations)   # (the lord's company stands by him)
        _stands = _stand_pins(town, set(ids), conn=conn)
        _spot = talk_spot(sc)       # the talk's own spot, as _player_sees judges it
        if _stands:
            cast_at = list(_stands.values())
        elif _spot is not None:
            cast_at = [_spot]
        else:
            cast_at = [spots.get(c) for c in ids if spots.get(c) is not None]
        from db import earshot as _ear_se
        return [b for b in ears
                if any(_within(spots.get(b["cid"]) or _ear_se.last_spot(town, b["cid"]), p)
                       for p in cast_at)]
    except Exception as exc:
        print(f"[scene] street earshot: the street's ears uncounted ({exc})")
        return []


def is_low(sc):
    """Is the talk being SPOKEN LOW right now - they are being private? The
    speaker's own voice (`sess.whispering`), or the last line a soul actually
    SAID having been filed low. A scene with nothing said yet is not."""
    if getattr(sc["sess"], "whispering", False):
        return True
    lines = sc.get("lines") or []
    stage = _stage_flags(sc, len(lines))
    lows = sc.get("line_low") or []
    for i in range(len(lines) - 1, -1, -1):
        if not stage[i]:
            return bool(lows[i]) if i < len(lows) else False
    return False


def is_private(sc):
    """A talk that is nobody else's to join: a courtship date, or a
    proposition or a flirt (ROMANTIC_TONES)."""
    return bool(sc.get("date") or sc.get("tone") in ROMANTIC_TONES
                or sc.get("tone") == "recruit" or sc.get("recruit_ctx")
                # bf1107b P4: a talk at the door is the page's and the
                # caller's alone; the lord's part in it is door_engine's chips.
                or sc.get("threshold"))


def _heard_by(sc, cid):
    """[(speaker cid, text, low)] - the lines of this talk `cid` stood in the
    room for, outside it, in order. Presence is the test (`line_ears`): a line
    said before she walked in is not hers, a stage direction is narration, and
    a line spoken low is hers as `low` (the caller shows the veil)."""
    out = []
    lines = sc.get("lines") or []
    stage = _stage_flags(sc, len(lines))
    lows = sc.get("line_low") or []
    by = sc.get("line_by") or []
    ears = sc.get("line_ears") or []
    for i, text in enumerate(lines):
        if stage[i] or i >= len(ears) or cid not in ears[i]:
            continue
        low = bool(lows[i]) if i < len(lows) else False
        if not low:
            try:
                from db import when as _when_hb
                if _when_hb.is_stage_direction(text):
                    continue
            except Exception:
                pass
        out.append((by[i] if i < len(by) else None, text, low))
    return out


def faces_seen_by(conn, viewer_cid, cids):
    """{cid: {"name", "label", "known", "roles", "gender", "is_noble"}} - what
    `viewer_cid` may CALL each of these souls: the name when they know it, the
    stranger's described figure when they do not (the same lookup
    `_label_maps_for` makes, batched). A soul the graph cannot find is left
    out - the caller says "someone", never a name it cannot vouch for."""
    ids = [c for c in dict.fromkeys(cids or ()) if c]
    out = {}
    if not ids:
        return out
    from db import name_knowledge as _nk
    try:
        r = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.name, c.roles, c.gender, "
            "coalesce(c.is_noble, false)", {"ids": ids})
        rows = []
        while r.has_next():
            rows.append(r.get_next())
    except Exception as exc:
        print(f"[scene] faces went unread: {exc}")
        return out
    for cid, name, roles, gender, noble in rows:
        known = (cid == viewer_cid) or _nk.knows_name(conn, viewer_cid, cid)
        label = name if known else _nk.stranger_descriptor(
            roles or [], gender=gender, is_noble=bool(noble))
        out[cid] = {"name": name, "label": label, "known": bool(known),
                    "roles": list(roles or []), "gender": gender,
                    "is_noble": bool(noble)}
    return out


def label_list(entries):
    """A list of faces ({"label", "known"}) as one run of names for the middle
    of a sentence: the first as it stands, a described figure after it with
    its article lowered ("Ysolde and a groom")."""
    out = []
    for i, e in enumerate(entries):
        lab = str(e.get("label") or "someone")
        if i and not e.get("known"):
            lab = lab[:1].lower() + lab[1:]
        out.append(lab)
    return out


def _mask_heard(text, faces):
    """A heard line with the true names of the speakers this listener cannot
    name put back as the figures she sees (name_knowledge's own pass)."""
    try:
        from db import name_knowledge as _nk
        strangers = [(f["name"], f["label"]) for f in faces.values()
                     if not f.get("known") and f.get("name")]
        return _nk._sub_names(text, strangers) if strangers else text
    except Exception:
        return text


def overheard_by(conn, sc, cid, limit=4):
    """What the soul `cid`, standing in the room but NOT in this talk, knows of
    it - the idle dossier's TALK IN THE ROOM:

      {"kind": "scene", "cids": [...the cast...], "names": [...as THEIR eyes
       name each...], "low": bool, "private": bool,
       "lines": [{"who": label, "text": str}, ...]}

    The lines are the last `limit` she HEARD (presence, `line_ears`; a low line
    is the veil, never the words; a stranger's name is the figure). None when
    the talk is not hers to overhear: she is in it, she left it, or it is on
    the road."""
    cast = members(sc)
    if cid in {m["cid"] for m in cast} or cid in (sc.get("left") or ()):
        return None
    if sc.get("walk"):
        return None
    faces = faces_seen_by(conn, cid, [m["cid"] for m in cast]
                          + [by for by, _t, _l in _heard_by(sc, cid)
                             if by])
    entries = [faces.get(m["cid"]) or {"label": "someone", "known": False}
               for m in cast]
    lines = []
    for by, text, low in _heard_by(sc, cid)[-limit:]:
        who = (faces.get(by) or {}).get("label") or "someone"
        shown = LOW_VEIL if low else _mask_heard(str(text)[:300], faces)
        lines.append({"who": who, "text": shown})
    return {"kind": "scene", "cids": [m["cid"] for m in cast],
            "names": label_list(entries), "low": is_low(sc),
            "private": is_private(sc), "lines": lines,
            "people": [dict(faces[m["cid"]], cid=m["cid"]) for m in cast
                       if m["cid"] in faces]}


def can_join(conn, sc, cid, locations, strangers=None):
    """May the soul `cid` step into this talk? -> (reason, first_meeting):
    `reason` is None when she may, else the one word for why not; `first_meeting`
    says she is a stranger to every member (then it is a first meeting for her,
    and only a light talk or a first meeting takes one in).

    The door's rules: the talk is live, in HER room and not on the road; it has
    begun (a joiner may not speak before the mover's own first words); it is not
    private (a date, a proposition, a flirt) and not spoken low; there is room
    (MAX_SCENE_SPEAKERS); she is not in it and has not left it once already; she
    is a stranger to every member only when the tone is talk or meet; a minor
    never joins a confrontation; and she is fit to speak (has a sheet).
    `strangers` is {cid: bool} - what the caller already read of each member
    (the snapshot's own call); a member not in it is judged by the name ledger."""
    if not sc or sc is not _scene:
        return "no talk", False
    room = locations.get(cid) if locations else None
    if not room or room != sc.get("room"):
        return "not here", False
    if sc.get("walk"):
        return "walking", False
    if is_private(sc):
        return "private", False
    cast = members(sc)
    if cid in {m["cid"] for m in cast}:
        return "member", False
    if cid in (sc.get("left") or ()):
        return "left", False
    if not sc.get("lines"):
        return "unspoken", False
    if is_low(sc):
        return "low", False
    if len(cast) >= MAX_SCENE_SPEAKERS:
        return "full", False
    tone = sc.get("tone")
    if tone is None:
        # A scene with no tone is a premise scene (a bite's): nobody's to join.
        return "private", False
    if tone == "confront":
        try:
            from db import ages as _ages_j
            from db import contact_engine as _ce_j
            _age = _ce_j.ages_of(conn, (cid,)).get(cid)
            if _age is None or _ages_j.is_minor(_age):
                return "minor", False
        except Exception as exc:
            print(f"[scene] minor fence failed closed: {exc}")
            return "minor", False
    strangers = strangers or {}
    first = True
    for m in cast:
        s = strangers.get(m["cid"])
        if s is None:
            try:
                from db import name_knowledge as _nk_j
                s = not _nk_j.knows_name(conn, cid, m["cid"])
            except Exception:
                s = False
        if not s:
            first = False
            break
    if first and tone not in ("talk", "meet"):
        return "stranger", True
    if not _fit_to_speak(conn, cid):
        return "thin", first
    return None, first


def join(conn, sc, joiner, opening, now_min, locations=None):
    """Seat `joiner` ({cid, name}) in the talk as a speaking member. The door's
    checks are `can_join`'s - this only does it. Their `opening`, when they have
    one, is their first line and is spoken NEXT (the same mechanical path the
    mover's own opening takes); with none, their first line is generated at
    their turn. Their budget is the tone's per-side budget, fresh from this
    moment. What she overheard from the room's edge becomes what she heard in
    the talk (her memory of it). Returns True."""
    cid = joiner["cid"]
    sess = sc["sess"]
    _cancel_queued_waits(cid, why="she stepped into a talk")
    sc.setdefault("joiners", []).append({"cid": cid, "name": joiner["name"]})
    sess.members.add(cid)
    # bf1107 C-TRANSCRIPT-2 (user 11-06: "people that join a conversation can
    # read all the whispered parts they wouldn't have heard yet"): the line
    # index she came in at. /api/scene/join reads it so a joiner is never
    # stamped into the audience of a whisper said before she stood there.
    sc.setdefault("joined_at", {})[cid] = len(sess.history)
    sc["turns"][cid] = 0
    sc.setdefault("join_next", []).append(cid)
    text = (opening or "").strip()[:220]
    if text:
        sc.setdefault("join_openings", {})[cid] = text
    sc["proposal"] = None
    # What she overheard is hers: the lines she stood in the room for go into
    # the record of what SHE heard of this talk, as her fellows' do.
    try:
        from db import when as _when_j
        names = _names_of(sc)
        book = sess.witnessed.setdefault(cid, [])
        # Read sess.history, whose Said items carry .heard/.in_room/.deeds
        # (review Neon diff2 #3: sc["lines"] holds plain strings, so veiled()
        # there found no deeds and a whisper's visible deed was lost). The ONE
        # rule `when.seen_as`: the words for a line she heard, the veil plus the
        # turn's deeds for a whisper she stood in the room for, nothing for one
        # she missed.
        _spk_names = set(names.values())
        for ln in list(sess.history):
            if not ln or len(ln) < 2 or ln[0] not in _spk_names:
                continue
            seen = _when_j.seen_as(ln[1], cid)
            if seen is not None:
                book.append((ln[0], _when_j.carry(seen)))
    except Exception as exc:
        print(f"[scene] what {joiner['name']} overheard went unkept: {exc}")
    try:
        sc["labels"] = _label_maps_for(conn, members(sc))
        sess.label_maps = sc["labels"]
    except Exception as exc:
        print(f"[scene] labels unrefreshed on a join: {exc}")
    if locations:
        try:
            sc["bystanders"] = _ears_now(conn, sc, locations)
        except Exception:
            pass
    cast = members(sc)
    print(f"[scene] {joiner['name']} steps into the talk of "
          f"{', '.join(w['name'] for w in cast[:-1])} "
          f"({len(cast)} speaking)")
    try:
        from db.idle_engine import _log_lane
        _log_lane("scene", cid, joiner["name"],
                  f"steps into the talk of {sc['a']['name']} and "
                  f"{sc['b']['name']}", now_min, target=sc["a"]["name"],
                  applied="scene:join")
    except Exception:
        pass
    return True


def _seat_invited(conn, sc, iids, locations, player_id, now_min):
    """A SCENE SOUL'S `invite` (W4.1): each soul she asked in goes through the
    drain's availability law (idle_engine.unfree_why - asleep, dead, in the
    lord's talk, feet claimed) and then THE door, `can_join`, never a copy of
    either. A refusal is logged and nothing else (no memory line, no deed).
    The lord is never drawn in by an NPC's act: he joins by his own click."""
    from db import idle_engine as _ie
    from db import drama_engine as _de
    lords = {player_id}
    try:
        import move_engine as _me_inv
        lords.add(_me_inv.player_id())
    except Exception:
        pass
    m = _main()
    lord_parley = set(getattr(m, "active_parley_members", None) or []) \
        if m else set()
    hour = (int(now_min) % 1440) // 60
    day_key = _de.date_of_abs(int(now_min)).isoformat()
    try:
        away = _ie._away_cids(conn, sc.get("fort"))
    except Exception:
        away = set()
    try:
        from db import errand_engine as _ee_inv
        errand_bound = _ee_inv.active_actor_cids()
    except Exception:
        errand_bound = set()
    for iid in list(dict.fromkeys(iids or ())):
        if not iid or sc is not _scene:
            continue
        if iid in lords:
            try:
                from db import handshake as _hs_inv
                _hs_inv._offers(sc["sess"]).pop(iid, None)
            except Exception:
                pass
            continue
        me, name = None, iid
        try:
            from db.household_generator import role_key_of
            from db import contact_engine as _ce_inv
            r = conn.execute("MATCH (c:Character {id: $i}) "
                             "RETURN c.name, c.roles", {"i": iid})
            if r.has_next():
                row = r.get_next()
                name = row[0] or iid
                me = {"cid": iid, "role_key": role_key_of(list(row[1] or [])),
                      "age": _ce_inv.ages_of(conn, (iid,)).get(iid)}
        except Exception as exc:
            print(f"[scene] invitee {iid} unread: {exc}")
        why = _ie.unfree_why(conn, iid, me, locations, lord_parley, away,
                             errand_bound, hour, day_key)
        # W4-fix (A4/C1): never pull a soul out of an active hold, a live
        # private hour abed, or a street meeting.
        if why is None:
            _n_inv = _ie._notes.get(iid) or {}
            _vh_inv = _n_inv.get("venue_hold") or {}
            if (_vh_inv.get("private")
                    and int(_n_inv.get("next_after") or 0) > int(now_min)):
                why = "she is abed"
            elif _ie.pose_of(iid) or _ie.walking_holds_of(iid):
                why = "she is already held"
            elif iid in busy_cids():
                why = "she is spoken for"
        if why is None:
            why, _first = can_join(conn, sc, iid, locations)
        if why is not None:
            # W4-fix (A4/C1): if an offer drew this invite, let it lapse.
            try:
                from db import handshake as _hs_inv
                _hs_inv._offers(sc["sess"]).pop(iid, None)
            except Exception:
                pass
            print(f"[scene] {name} is asked into the talk but does not "
                  f"come: {why}")
            continue
        join(conn, sc, {"cid": iid, "name": name}, "", now_min, locations)


def _remember_talk(sc, who, present_ids):
    """`who` carries the talk away: their own subjective memory of what they
    heard, one model call on a thread - parked while the lord's own parley runs
    (parked, never dropped). The words each soul heard are `sess.witnessed`,
    refreshed through the labels THEY know (F3)."""
    m = _main()
    if m is None or int(sc.get("real_lines") or 0) < 1:
        return
    sess = sc["sess"]
    heard = sess.witnessed.get(who["cid"]) or []
    if not heard:
        return
    vm = (sc.get("labels") or {}).get(who["cid"]) or {}
    if vm:
        _cid_by_nm = {x["name"]: x["cid"] for x in list(members(sc)) + list(sc.get("bystanders") or ())
                      if isinstance(x, dict) and x.get("name") and x.get("cid")}
        try:
            from db import when as _when_rm
            _stamped = []
            for n0, t0 in heard:
                if not _when_rm.speaker_id_of(t0) and _cid_by_nm.get(n0):
                    t0 = _when_rm.said(t0, speaker_id=_cid_by_nm[n0])
                _stamped.append((vm.get(n0, n0), t0))
            heard = _stamped
        except Exception:
            heard = [(vm.get(n0, n0), t0) for n0, t0 in heard]
    _actual = list(dict.fromkeys([c for c in (sc.get("line_by") or ()) if c] + [who["cid"]]))
    try:
        import parley_turn as _pt_rm
        if (_sp_rm := _pt_rm.speaker_ids_from_turns(getattr(m, "conn", None), sess.witnessed.get(who["cid"]) or [], candidate_ids=present_ids)):
            _actual = list(dict.fromkeys(_sp_rm + [who["cid"]]))
    except Exception: pass
    try:
        import threading

        def _start_mem(_who=who, _heard=list(heard),
                       _pair=list(_actual)):
            threading.Thread(
                target=m.generate_single_character_memory,
                args=(_who["cid"], _who["name"], "", _heard, _pair),
                daemon=True).start()
            return True
        # A background talk that closes while the LORD is mid-parley parks its
        # reflections until he is done (an LLM call each) - parked, never
        # dropped (2026-09-27, parley_session.player_parley_busy).
        _parked = False
        try:
            import parley_session as _ps_nm
            _parked = _ps_nm.defer_while_parley(
                _start_mem, label=f"{who['name']}'s memory of a scene")
        except Exception as _pnx:
            print(f"[scene] parley check skipped: {_pnx}")
        if not _parked:
            _start_mem()
    except Exception as exc:
        print(f"[scene] {who['name']} will not remember it: {exc}")


def _cool_down(sc, who):
    """The talk cost them their turn (scene hardening M4): they walk away on a
    short cooldown - back-to-back scenes must not chain-lock the one background
    slot - and their next decision waits a breath in real time so the LTM
    summary of THIS talk lands before it is read."""
    try:
        from db import idle_engine as _ie
        n = _ie._note(who["cid"])
        n["next_after"] = max(n.get("next_after", 0),
                              int(sc.get("last_now_min") or sc["opened_min"])
                              + _ie.TURN_COOLDOWN_MIN)
        n["not_before_real"] = time.monotonic() + 12.0
    except Exception as exc:
        print(f"[scene] cooldown skipped: {exc}")


def _depart(conn, sc, cid, why, remember=True):
    """One speaker LEAVES the talk - walked off, said farewell, was drawn away
    by the lord, is gone - and it goes on without them. True when they left (two
    or more remain); False, and nothing done, when the cast is only two (or they
    are no member): the caller closes the whole talk, as a farewell always did.

    She keeps what she heard (her memory is written now, not at the close), is
    freed from the slot (`sess.members`), is on the short cooldown like any who
    leaves a talk, and may not come back into it (`left`). The pair is struck
    afresh from whoever remains; the exchange's key does not change."""
    cast = members(sc)
    who = next((m for m in cast if m["cid"] == cid), None)
    if who is None or len(cast) <= 2:
        return False
    rest = [m for m in cast if m["cid"] != cid]
    sess = sc["sess"]
    sc["a"], sc["b"] = rest[0], rest[1]
    sc["joiners"] = rest[2:]
    sess.members.discard(cid)
    sc.setdefault("left", []).append(cid)
    sc.setdefault("left_names", {})[cid] = who["name"]
    jn = sc.get("join_next")
    if jn and cid in jn:
        jn.remove(cid)
    (sc.get("join_openings") or {}).pop(cid, None)
    try:
        from db import handshake as _hs_dep
        _offs = _hs_dep._offers(sess)
        for _ok in [
            k for k, r in list(_offs.items())
            if k == cid or (isinstance(r, dict) and r.get("actor_cid") == cid)
        ]:
            _offs.pop(_ok, None)
    except Exception:
        pass
    prop = sc.get("proposal")
    if prop and prop.get("by") == cid:
        sc["proposal"] = None
    if conn is not None:
        try:
            sc["labels"] = _label_maps_for(conn, rest)
            sess.label_maps = sc["labels"]
        except Exception:
            pass
    print(f"[scene] {who['name']} leaves the talk - {why} "
          f"({len(rest)} remain)")
    try:
        from db.idle_engine import _log_lane
        _log_lane("scene", cid, who["name"], f"leaves the talk - {why}",
                  int(sc.get("last_now_min") or sc["opened_min"]),
                  target=rest[0]["name"], applied="scene:leave")
    except Exception:
        pass
    # W4.2 (G#18): whatever took her out of the talk, she lets go of whoever
    # she held - a hold is never left standing across a talk she has left.
    if conn is not None:
        _release_member(conn, cid, int(sc.get("last_now_min") or sc["opened_min"]),
                        why, player_id=_player_id_now(),
                        rolled=sess.bed_rolled_with)
    if remember:
        _remember_talk(sc, who, [m["cid"] for m in cast])
        _cool_down(sc, who)
    return True


def leave(conn, cid, why):
    """The public door out of the live talk for ONE speaker (a summons took
    them, a lane drew them away): True when the talk goes on without them (two
    or more remain), False when it cannot - the caller closes it."""
    return bool(_scene) and _depart(conn, _scene, cid, why)


def _sort_the_cast(conn, sc, locations):
    """Who still stands together. The talk is held in the room most of its
    members stand in (the mover's room breaks a tie); anyone elsewhere LEAVES
    it (`_depart`). When fewer than two stand together there is no talk left:
    it closes, 'they parted' - which, for a pair, is exactly the old check.
    Returns 'scene:parted' when it closed, else None."""
    cast = members(sc)
    rooms = {}
    for m in cast:
        rooms.setdefault(locations.get(m["cid"]), []).append(m)
    if len(rooms) <= 1:
        return None
    # bf1107b P4: across one doorway they stand together by design.
    if sc.get("threshold") and set(rooms) <= set(sc["threshold"]):
        return None
    best = max(rooms.values(),
               key=lambda g: (len(g), -min(cast.index(x) for x in g)))
    if len(best) < 2:
        close("they parted")
        return "scene:parted"
    for m in cast:
        if m not in best:
            _depart(conn, sc, m["cid"], "walked away from it")
    return None


def _lord_took(conn, sc, parley_members, speaker=None):
    """The lord has drawn some of the cast into his own parley. If two or more
    remain outside it, those he took LEAVE and the talk goes on; otherwise it
    closes ('the lord called one of them away'). Returns the verdict string
    when the talk ended or the speaker's line is moot, else None."""
    cast = members(sc)
    taken = [m for m in cast if m["cid"] in parley_members]
    if not taken:
        return None
    if len(cast) - len(taken) >= 2:
        for t in taken:
            _depart(conn, sc, t["cid"], "the lord called them away")
        if speaker is not None and speaker["cid"] in {t["cid"] for t in taken}:
            return "scene:interrupted"
        return None
    close("the lord called one of them away")
    return "scene:interrupted"


def _teach_tell_deed(conn, sc, speaker, others, line, seen, low, player_id, now_min, *, deed_ids=None):
    """Teach errand `tell_deed` and/or structured `tell` acts to listeners via deeds.learn."""
    if not line: return []
    todo = []
    if deed_ids is None:
        if sc.get("tell_deed"):
            todo.append((sc["tell_deed"], sc.get("tell_from") or speaker["cid"], True))
            sc["tell_deed"] = sc["tell_from"] = None
    else:
        todo = [(_did, speaker["cid"], False) for _did in dict.fromkeys(d for d in deed_ids if d)]
    if not todo: return []
    taught_any = []
    try:
        from db import deeds as _dd_go, word_spread as _ws_go
        other_cids = [c for c in dict.fromkeys((o["cid"] if isinstance(o, dict) else o) for o in (others or ()) if o) if c and c != speaker["cid"]]
        by_cids = [b["cid"] for b in (sc.get("bystanders") or ()) if isinstance(b, dict) and b.get("cid") and b["cid"] != speaker["cid"]]
        for _did_go, _from_go, _is_errand in todo:
            _hearers = list(other_cids)
            if not low:
                _allow_by = True
                if _is_errand:
                    _d_go = _dd_go.get(conn, _did_go)
                    _pub_go = _ws_go._publicity(_d_go) if _d_go else ""
                    _allow_by = bool(_d_go and _pub_go == "public" and not _ws_go._is_crime_side(_d_go, _pub_go, _dd_go.is_shameful(_d_go)))
                if _allow_by:
                    _hearers.extend(c for c in by_cids if c not in _hearers)
                    if seen and player_id and player_id not in _hearers and player_id != speaker["cid"]: _hearers.append(player_id)
            if not _hearers: continue
            for _hc in _hearers:
                _dd_go.learn(conn, _hc, _did_go, "told", now_min, queue=False, source=(_from_go if _hc in other_cids else speaker["cid"]))
            _ws_go.on_told_by(conn, _from_go, _did_go, now_min); taught_any.append(_did_go)
            _crows = _dd_go.cast_bulk(conn, [_did_go]).get(_did_go, [])
            _cids = list({c for c, _ in _crows})
            if _cids:
                _kn = {(r[0], r[1]) for r in _ws_go._rows(conn, "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) WHERE a.id IN $hs AND b.id IN $cs RETURN a.id, b.id", {"hs": _hearers, "cs": _cids})}
                _ntodo = []
                for _hc in _hearers: _ws_go._queue_cast_names(_hc, _crows, _kn, _ntodo)
                _ws_go._flush_names(conn, _ntodo, now_min)
    except Exception as _gex:
        print(f"[scene] tell_deed propagation skipped: {_gex}")
    return taught_any


def _speak_opening(conn, sc, speaker, line, now_min, locations, player_id,
                   refresh_ears=False):
    """A staged line spoken WITHOUT the model: the mover's rehearsed opening, or
    a joiner's first words (scene hardening M4). Seeded mechanically - history,
    witnesses, the ear, the beat, the monitor row and the voiced-name scan all
    land exactly as for a generated line."""
    cast = members(sc)
    others = [w for w in cast if w["cid"] != speaker["cid"]]
    line = line.strip()[:220]
    sc["sess"].members.update({w["cid"] for w in cast})
    if refresh_ears and locations:
        try:
            sc["bystanders"] = _ears_now(conn, sc, locations)
        except Exception:
            pass
    _seen_open = _player_sees(locations, player_id, conn, [speaker["cid"]])
    # bf1107 E-IDLE-3: a blackmail opening is spoken low before ears too (the
    # shakedown is as private as a proposition or a recruitment).
    _low_open = bool(sc.get("tone") in ("proposition", "recruit", "blackmail") and sc.get("bystanders")) or getattr(sc["sess"], "whispering", False)
    if _low_open and others and not _ensure_whisper_proximity(conn, sc, speaker["cid"], others[0]["cid"], now_min, locations):
        _low_open = False
    if hasattr(sc["sess"], "set_voice"):
        sc["sess"].set_voice(speaker["cid"], _low_open)
    _op_voice = "whisper" if _low_open and not (line.startswith("*") and line.endswith("*") and '"' not in line) else None
    try:
        from db import when as _when
        line = _when.said(line, _when.current_abs(), voice=_op_voice, speaker_id=speaker["cid"])
    except Exception:
        pass
    sc["sess"].history.append((speaker["name"], line))
    _top_up_hist(sc, _seen_open, player_id)
    for who in cast:
        sc["sess"].witnessed.setdefault(who["cid"], []).append(
            (speaker["name"], line))
    sc["turns"][speaker["cid"]] += 1
    _note_spoke(sc, speaker["cid"])
    sc["lines"].append(line)
    sc["line_by"].append(speaker["cid"])
    sc.setdefault("line_heard", []).append(_seen_open)
    # A PROPOSITION OPENED IN COMPANY IS SPOKEN LOW. The mover's rehearsed
    # first words are the one line nobody generated with the room in
    # front of them, so the earshot directive below cannot reach it — and
    # "come to my chamber" said out loud across a hall full of servants is
    # the very thing this is for. Filed low, the room hears the lean-in
    # and not the words (room_exchange masks it); the transcript,
    # the referee and their own memories keep the true line.
    sc["line_low"].append(_low_open)
    _file_ears(sc)
    _teach_tell_deed(conn, sc, speaker, others, line, _seen_open, _low_open,
                     player_id, now_min)
    try:
        from db.idle_engine import _log_lane
        _log_lane("scene", speaker["cid"], speaker["name"],
                  f"“{line}”", now_min,
                  target=others[0]["name"], applied="scene:line")
    except Exception:
        pass
    try:
        from db import name_knowledge as _nk
        hearers = [w["cid"] for w in others]
        if _player_sees(locations, player_id, conn, [speaker["cid"]]):
            hearers.append(player_id)
        _nk.scan_text_for_names(
            conn, _nk.strip_narration(line),
            [(w["cid"], w["name"]) for w in cast],
            hearers, now_min, voiced=[(speaker["cid"], line)])
    except Exception as exc:
        print(f"[scene] opening name scan skipped: {exc}")
    # If the lord is here the opening is a bubble over the speaker's head,
    # like every line after it.
    _hear(conn, sc, _seen_open, player_id)
    return "scene:line"


def _two_hander(sc):
    """A walk is for TWO. A scene a multi-person parley was handed off into
    keeps the others in `sess.members` while only the first two speak - taking
    two of three souls out of a room would strand the third mid-talk."""
    ids = {sc["a"]["cid"], sc["b"]["cid"]}
    return not (set(getattr(sc["sess"], "members", ()) or ()) - ids)


def _proposal_of(turn):
    """The place this turn's speaker asked to walk to - {"to": place id,
    "name": label} - or None. `go` and `lead` both resolve (dialogue_actions.
    execute_structured) to ONE `goto` result carrying the REAL place id, off the
    very list the prompt offered; a bracket-lane goto names only words and
    carries no id, so it proposes nothing."""
    for a in (turn.get("actions") or ()):
        if (isinstance(a, dict) and a.get("kind") == "goto" and a.get("ok")
                and a.get("target_id")):
            return {"to": a["target_id"],
                    "name": str(a.get("target") or "").strip()}
    return None


def _follows(turn):
    """Does this turn carry a `follow` act (not an `unfollow`)?"""
    return any(isinstance(a, dict) and a.get("kind") == "follow"
               and a.get("ok") and a.get("value") is True
               for a in (turn.get("actions") or ()))


def _place_name(conn, rid):
    try:
        r = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.name",
                         {"id": rid})
        return (r.get_next()[0] if r.has_next() else None) or "there"
    except Exception:
        return "there"


def _file_walk_narration(conn, sc, by, text_for_lord, text_true, locations,
                         player_id, now_min):
    """The walk's narration, fixed text: filed beside the spoken lines (the
    LORD's names on it - the room's box reads this copy), kept in both souls'
    witnessed record under TRUE names (their memory of the evening and the
    reckoning's read), and shown in the monitor. Never a soul's voice, and
    deliberately NOT in `sess.history`: the next speaker's prompt takes its
    'what was just said' off the history tail, and a narrator is nobody."""
    seen = _player_sees(locations, player_id, conn, [by])
    _file_stage_line(sc, by, text_for_lord, False, seen)
    _by_name = next((w["name"] for w in (sc["a"], sc["b"])
                     if w["cid"] == by), sc["a"]["name"])
    for who in (sc["a"], sc["b"]):
        sc["sess"].witnessed.setdefault(who["cid"], []).append(
            (_by_name, text_true))
    try:
        from db.idle_engine import _log_lane
        _who = sc["a"] if sc["a"]["cid"] == by else sc["b"]
        _other = sc["b"] if _who is sc["a"] else sc["a"]
        _log_lane("scene", _who["cid"], _who["name"], text_true, now_min,
                  target=_other["name"], applied="scene:walk")
    except Exception:
        pass


def _drop_walk_goto(conn, cid, now_min, arrived):
    """Release a soul's scene-walk goto lane - and ONLY ours (a goto of
    another purpose is somebody else's errand). Arrived: the lane's own quiet
    ending. Otherwise the note is simply dropped, mid-route."""
    if not cid:
        return
    try:
        from db import idle_engine as ie
        g = (ie._notes.get(cid) or {}).get("goto")
        if not g or g.get("purpose") != WALK_PURPOSE:
            return
        if arrived and conn is not None:
            ie._end_goto(conn, cid, now_min, arrived=True)
        else:
            ie._note(cid).pop("goto", None)
    except Exception as exc:
        print(f"[scene] walk lane release skipped for {cid}: {exc}")


# bf1107 B-SCENE-2: the rooms an intimate talk may walk to besides a chamber
# someone SLEEPS in (door_locks.BARRED_KINDS are the private chambers).
_PRIVATE_EXTRA_ROLES = ("servant_dorm", "servants_quarters", "loft")


def _intimate_scene(sc):
    """A proposition scene, or one whose pair stand in an intimate / coupling
    hold: the talks that may only walk somewhere private."""
    if sc.get("tone") == "proposition":
        return True
    try:
        from db import idle_engine as ie
        p = ie.pose_of(sc["a"]["cid"]) or {}
        return (sc["b"]["cid"] in (p.get("partners") or [])
                and (p.get("nature") or "tender") in ("intimate", "coupling"))
    except Exception:
        return False


def private_place(conn, room_id, cids, locations, now_min, player_id=None):
    """Is `room_id` a private place for the souls `cids`? A private chamber
    (door_locks.BARRED_KINDS), the servants' quarters, or a room one of them
    SLEEPS in with no other awake soul in it. Fails CLOSED."""
    if not room_id:
        return False
    try:
        from db import door_locks
        role = door_locks._role_of(conn, room_id)
        if role in door_locks.BARRED_KINDS or role in _PRIVATE_EXTRA_ROLES:
            return True
        ids = [c for c in cids if c]
        r = conn.execute(
            "MATCH (c:Character)-[:SLEEPS_AT]->(l:LocationNode {id: $r}) "
            "WHERE c.id IN $ids RETURN count(c)", {"r": room_id, "ids": ids})
        if r.has_next() and (r.get_next()[0] or 0) > 0:
            return not _awake_others_in_room(conn, room_id, set(ids),
                                             locations, now_min, player_id)
    except Exception as exc:
        print(f"[scene] privacy of {room_id} unread (failed closed): {exc}")
    return False


def _propose_walk(conn, sc, speaker, mine, locations):
    """Record a PENDING walk - or say why not. Nobody moves."""
    here = locations.get(speaker["cid"])
    dest = mine["to"]
    name = mine.get("name") or _place_name(conn, dest)
    if not here or dest == here:
        return
    # bf1107 B-SCENE-2 (user report 20261106-211610: a proposition scene
    # walked to the Great Hall "to find a bed"): an intimate scene proposes
    # only PRIVATE destinations.
    if _intimate_scene(sc) and not private_place(
            conn, dest, member_cids(sc), locations,
            int(sc.get("last_now_min") or 0)):
        print(f"[scene] {speaker['name']} asked to walk to {name}, but it is "
              f"no private place for this talk - no proposal")
        return
    _refused_pw = sc.get("refused_rooms") or []
    _step_pw = None
    if _refused_pw:
        try:
            from db import idle_engine as _ie_pw
            _step_pw = _ie_pw._first_step(conn, here, dest)
        except Exception:
            _step_pw = None
    if dest in _refused_pw or (_step_pw and _step_pw in _refused_pw):
        print(f"[scene] {speaker['name']} asked to walk to {name}, but a door "
              f"refused them there already - no proposal")
        return
    if name.strip().lower() == _place_name(conn, here).strip().lower():
        print(f"[scene] {speaker['name']} asked to walk to {name}, which is "
              f"what the room they stand in is called - no proposal")
        return
    try:
        from db import idle_engine as ie
        if ie._first_step(conn, here, dest) is None:
            print(f"[scene] {speaker['name']} asked to walk to {name}, but "
                  f"there is no way there from here - no proposal")
            return
    except Exception as exc:
        print(f"[scene] walk reachability unchecked: {exc}")
        return
    sc["proposal"] = {"by": speaker["cid"], "to": dest, "name": name,
                      "turn": sum(int(v or 0) for v in sc["turns"].values())}
    print(f"[scene] {speaker['name']} would have the other walk with them "
          f"to {name} - pending their answer")


def _judge_walk(conn, fort_id, sc, speaker, turn, locations, player_id,
                now_min):
    """The scene's walk, one turn at a time (module docstring). Returns a
    verdict string when the walk BEGAN or failed to, else None."""
    if not _two_hander(sc) or sc.get("threshold"):
        # (bf1107b P4: nobody walks off a talk across a doorway)
        sc["proposal"] = None
        return None
    prop = sc.get("proposal")
    mine = _proposal_of(turn)
    if prop and speaker["cid"] != prop["by"]:
        # THE ANSWER - one turn to give it.
        sc["proposal"] = None
        if _follows(turn) or (mine and mine["to"] == prop["to"]):
            return _begin_walk(conn, fort_id, sc, prop, locations, player_id,
                               now_min)
        print(f"[scene] {speaker['name']} did not go along - the walk to "
              f"{prop['name']} lapses")
    elif prop:
        if mine and mine["to"] == prop["to"]:
            return None          # asked again: it stands as it was
        # The asker spoke again and let it drop (or named another place).
        sc["proposal"] = None
    if mine:
        _propose_walk(conn, sc, speaker, mine, locations)
    return None


def _begin_walk(conn, fort_id, sc, prop, locations, player_id, now_min):
    """Accepted: both souls are handed to the goto lane (the asker begins
    first and leads the narration; both set off on the same pulse)."""
    from db import idle_engine as ie
    leader = sc["a"] if sc["a"]["cid"] == prop["by"] else sc["b"]
    follower = sc["b"] if leader is sc["a"] else sc["a"]
    began = []
    try:
        # bf1107 B-SCENE-2: nobody walks out of a COUPLING (it would end with
        # no finish and no roll); the walk lapses and the talk goes on.
        if ((ie.pose_of(leader["cid"]) or {}).get("nature") == "coupling"
                and follower["cid"] in (ie.pose_of(leader["cid"]) or {}).get(
                    "partners", [])):
            print(f"[scene] the walk to {prop['name']} lapses: they are "
                  f"lying together")
            return None
    except Exception:
        pass
    # A PAIR IN A WALKING HOLD (plans/walk-together.md P2, law 5/6) walks as
    # ONE party: the proposer's goto, and the partner is CARRIED by his step
    # (idle_engine._hold_carry_partners) - two independent gotos would be
    # `_begin_goto` popping the hold's follow note and the pair splitting.
    # begin_walk_together re-points an arm note the other way round first.
    # Unheld pairs: unchanged.
    held = follower["cid"] in ie.walking_hold_partners(leader["cid"])
    # bf1107 B-SCENE-2 (user report 20261106-211610/231020: a walk mid-embrace
    # tore the hold - "location changed" - and the pair could never be
    # intimate again): a STATIONARY intimate hold is saved on the scene,
    # released for the walk, and put back on arrival (_arrive). An embrace
    # cannot cross a room; WALKING_HOLDS stay as they are.
    sc["walk_hold"] = None
    if not held:
        try:
            _ph = ie.pose_of(leader["cid"]) or {}
            if (follower["cid"] in (_ph.get("partners") or [])
                    and _ph.get("verb") not in ie.WALKING_HOLDS):
                if (_ph.get("nature") or "tender") == "intimate":
                    sc["walk_hold"] = {
                        "verb": _ph.get("verb"), "nature": "intimate",
                        "variant": _ph.get("variant"),
                        "variant_by": _ph.get("variant_by"),
                        "moved_by": _ph.get("moved_by"),
                        "by": _ph.get("approach_by")}
                ie.end_pose(conn, leader["cid"], now_min,
                            reason="the pair set out to walk")
        except Exception as exc:
            print(f"[scene] the hold was not set down for the walk: {exc}")
    if held:
        res = ie.begin_walk_together(
            conn, leader["cid"], leader["name"], follower["cid"],
            follower["name"], prop["to"], prop["name"], locations, now_min,
            purpose=WALK_PURPOSE)
        if res != "goto:begin":
            print(f"[scene] the held walk to {prop['name']} could not begin: "
                  f"{leader['name']} - {res}")
            close(f"the walk to {prop['name']} could not begin "
                  f"({leader['name']}: {res})")
            return "scene:walk-failed"
        began.append(leader["cid"])
    for who in (() if held else (leader, follower)):
        res = ie._begin_goto(conn, fort_id, who["cid"], who["name"],
                             prop["to"], prop["name"], locations, now_min)
        if res != "goto:begin":
            for c in began:
                _drop_walk_goto(conn, c, now_min, arrived=False)
            print(f"[scene] the walk to {prop['name']} could not begin: "
                  f"{who['name']} - {res}")
            close(f"the walk to {prop['name']} could not begin "
                  f"({who['name']}: {res})")
            return "scene:walk-failed"
        ie._note(who["cid"])["goto"]["purpose"] = WALK_PURPOSE
        began.append(who["cid"])
    sc["walks"] = int(sc.get("walks") or 0) + 1
    sc["walk"] = {"leader": leader["cid"], "follower": follower["cid"],
                  "to": prop["to"], "name": prop["name"],
                  "from": locations.get(leader["cid"]), "ticks": 0,
                  "held": bool(held),
                  "started_min": now_min}
    print(f"[scene] {leader['name']} leads {follower['name']} toward "
          f"{prop['name']}")
    _note_talk_over(sc)         # they are leaving the room: no Join on the bubble
    _file_walk_narration(
        conn, sc, leader["cid"],
        f"*{_lord_name(conn, leader, player_id)} leads "
        f"{_lord_name(conn, follower, player_id)} toward {prop['name']}.*",
        f"*{leader['name']} leads {follower['name']} toward {prop['name']}.*",
        locations, player_id, now_min)
    return "scene:walk"


def _walk_tick(conn, sc, locations, player_id, now_min):
    """One pulse of a walk: no LLM, no turn. Both in the target room -> the
    talk resumes there; a soul whose lane is gone before arriving -> the walk
    failed and the scene closes."""
    w = sc["walk"]
    to = w["to"]
    w["ticks"] = int(w.get("ticks") or 0) + 1
    ids = (w["leader"], w["follower"])
    here = {c: locations.get(c) for c in ids}
    if all(r == to for r in here.values()):
        return _arrive(conn, sc, locations, player_id, now_min)
    names = {sc["a"]["cid"]: sc["a"]["name"], sc["b"]["cid"]: sc["b"]["name"]}
    try:
        from db import idle_engine as ie
        notes = ie._notes
    except Exception:
        notes = {}
    for cid in ids:
        if here[cid] == to:
            continue                    # arrived first; waits for the other
        if w.get("held") and cid == w["follower"]:
            # CARRIED: no goto of her own. She walks while the hold stands
            # and the leader's lane (checked in his own turn of this loop)
            # carries her; a hold let go on the way is a walk that failed.
            try:
                still = w["leader"] in ie.walking_hold_partners(cid)
            except Exception:
                still = False
            if still:
                continue
            close(f"the walk to {w['name']} failed - "
                  f"{names.get(cid, 'one of them')} let go on the way")
            return "scene:walk-failed"
        g = (notes.get(cid) or {}).get("goto")
        if not g or g.get("dest") != to or g.get("purpose") != WALK_PURPOSE:
            # A DOOR THAT REFUSED THEM IS NOT THE END OF THE TALK (user,
            # 2026-10-12): idle_engine ends a barred goto and leaves no mark,
            # so the refusal is read off door law itself.
            if _barred_by_door(conn, sc, locations, now_min):
                return _walk_barred(conn, sc, locations, player_id, now_min)
            close(f"the walk to {w['name']} failed - "
                  f"{names.get(cid, 'one of them')} was stopped on the way")
            return "scene:walk-failed"
    if w["ticks"] > WALK_MAX_TICKS:
        close(f"the walk to {w['name']} went nowhere")
        return "scene:walk-failed"
    return "scene:walking"


def _barred_by_door(conn, sc, locations, now_min):
    """Did a DOOR stop this walk? Idle_engine's `_advance_gotos` ends a barred
    goto (`goto:barred`) with no record kept, so ask door law the same
    question it asked: for a walker still short of the target, is the first
    step of the way a room `_door_allows` refuses (and not lifted by the
    partner's owner pass, W4.7)? Only when both souls stand in ONE room (the
    talk can go on where they stand); else False and the caller's old close
    stands."""
    w = sc.get("walk") or {}
    ids = (w.get("leader"), w.get("follower"))
    try:
        from db import idle_engine as ie
        if len({locations.get(c) for c in ids}) != 1:
            return False
        refused = False
        for cid in ids:
            room = locations.get(cid)
            if not room or room == w.get("to"):
                continue
            step = ie._first_step(conn, room, w["to"])
            other = (w.get("follower") if cid == w.get("leader")
                     else w.get("leader"))
            if (step is not None
                    and not ie._door_allows(conn, cid, step, now_min, locations)
                    and not ie._owner_owns_pass(
                        conn, cid, room, step, other, now_min, locations,
                        host_stepping=True)):
                refused = True
        return refused
    except Exception as exc:
        print(f"[scene] door-refusal check skipped: {exc}")
        return False


def _restore_walk_hold(conn, sc, locations, player_id, now_min, where=None):
    """bf1107 B-SCENE-2: the intimate hold `_begin_walk` set down for the walk
    is taken up again between the two, where they stand - on arrival (_arrive)
    and, W4.2 (G#20), when the way was shut (_walk_barred: they talk on where
    they stood, in the hold they had). Not when they stand apart, and not
    (W4.2) before an AWAKE OTHER in the room: the arrival's own note tells them
    they are not alone, and a hold they want back is offered again through the
    deed path, where the room reacts. `sc["walk_hold"]` is None after it.
    The variant is kept only for a STANDING shape (bind_rules.VARIANTS
    ["standing"] - from_behind, side): a lap, lying or kneeling shape cannot
    be held standing after a walk. -> True when the hold was taken up."""
    _wh, sc["walk_hold"] = sc.get("walk_hold"), None
    if not _wh:
        return False
    try:
        from db import idle_engine as _ie_wh
        _pair = [sc["a"]["cid"], sc["b"]["cid"]]
        if len({locations.get(c) for c in _pair}) != 1:
            return False
        _scene_cids = set(_pair)
        if sc.get("sess") and hasattr(sc["sess"], "members"):
            _scene_cids.update(sc["sess"].members or ())
        _others = _awake_others_in_room(conn, locations.get(_pair[0]), _scene_cids,
                                        locations, now_min, player_id)
        if _others:
            print(f"[scene] the {_wh['verb']} is not taken up again: "
                  f"{_join_names([x['name'] for x in _others])} awake there")
            return False
        _ie_wh.begin_pose(conn, _wh["verb"], _pair, now_min,
                          locations, by_cid=_wh.get("by"))
        _ie_wh.set_pose_nature(_pair[0], _wh["nature"])
        if _wh.get("variant") in ("from_behind", "side"):
            _ie_wh.set_pose_variant(
                _pair[0], _wh["variant"], by=_wh.get("variant_by"),
                moved=_wh.get("moved_by"))
        print(f"[scene] the {_wh['verb']} is taken up again in "
              f"{where or sc.get('room')}")
        return True
    except Exception as exc:
        print(f"[scene] the hold was not taken up again: {exc}")
        return False


def _walk_barred(conn, sc, locations, player_id, now_min):
    """The way was shut: the WALK ends, the SCENE does not. They talk on where
    they stand and may name another place; the refused room is never proposed
    again in this scene. `sc["walks"]` IS given back: a walk that never arrived
    gave no top-up and cannot ping-pong (the refused list bars the room), and
    the date's ONE walk must not be spent at a door, or "pick another place"
    (user, 2026-10-12) is offered nowhere."""
    w = sc["walk"]
    sc["walks"] = max(0, int(sc.get("walks") or 0) - 1)
    for cid in (w["leader"], w["follower"]):
        _drop_walk_goto(conn, cid, now_min, arrived=False)
    sc["walk"] = None
    sc["proposal"] = None
    # A walking hold needs no undoing: the hold is the pair's own and stays
    # ("stay, and neither of you moves"); the walk only ever added the leader's
    # goto, dropped above.
    here = locations.get(w["leader"]) or locations.get(w["follower"])
    if here:
        sc["room"] = here
    # W4.2 (G#20): an intimate hold set down for the walk is taken up again
    # where they stand (was: never restored after a shut door).
    _restore_walk_hold(conn, sc, locations, player_id, now_min, where=here)
    refused = sc.setdefault("refused_rooms", [])
    if w["to"] not in refused:
        refused.append(w["to"])
    # The DOOR that refused them, too (review 10-12): another place past the
    # same door would loop on it.
    try:
        from db import idle_engine as _ie_wb
        _step_wb = _ie_wb._first_step(conn, here, w["to"]) if here else None
        if _step_wb and _step_wb != w["to"] and _step_wb not in refused:
            refused.append(_step_wb)
    except Exception:
        pass
    here_name = _place_name(conn, here) if here else "there"
    sc["barred_note"] = WALK_BARRED.format(place=w["name"], here=here_name)
    try:
        sc["bystanders"] = _street_ears(conn, sc, _bystanders(
            conn, locations, sc["room"], sc["a"]["cid"], sc["b"]["cid"]),
            locations)   # Towns B4: a street's ears are its earshot
    except Exception:
        pass
    print(f"[scene] {sc['a']['name']} and {sc['b']['name']}: the way to "
          f"{w['name']} is shut - they talk on in {here_name}")
    return "scene:walk-barred"


def _arrive(conn, sc, locations, player_id, now_min):
    """Both stand in the target room: the scene is HERE now."""
    w = sc["walk"]
    sc["walk"] = None
    for cid in (w["leader"], w["follower"]):
        _drop_walk_goto(conn, cid, now_min, arrived=True)
        try:
            from db import order_engine as _oe_ar
            if _oe_ar.active_order(conn, cid, now_min) is None:
                _oe_ar.set_self_order(conn, cid, w["to"], w["name"], GO_ARRIVAL_HOLD_MIN, now_min, why=f"walked to {w['name']}", origin="spoke", live_self_orders=0)
                _oe_ar.mark_arrived(conn, cid, now_min)
        except Exception: pass
    sc["room"] = w["to"]
    # bf1107 B-SCENE-2: the intimate hold set down for the walk comes back on
    # arrival, between the two, in the room they walked to.
    _restore_walk_hold(conn, sc, locations, player_id, now_min, where=w["name"])
    # A DATE THAT SPENT ITS TURNS ARRANGING THE WALK STILL GETS A REAL
    # CONVERSATION AT THE NEW PLACE (user, 2026-10-05): everyone arrives with at
    # least WALK_TOP_UP_TURNS left - never fewer than they had, never more than
    # the scene's own cap. Once per walk; a second walk tops up again.
    # ...but only the talk's first WALK_TOPUPS_PER_SCENE arrivals: past that a
    # walk still works and no longer buys turns (see the guards' comment).
    cap = int(sc.get("max_turns") or MAX_TURNS_EACH)
    floor_ = max(0, cap - WALK_TOP_UP_TURNS)
    if sc.get("moment"):
        pass          # user 11-08: the proposition's last lines are never topped up
    elif int(sc.get("walks") or 0) <= WALK_TOPUPS_PER_SCENE:
        for who in (sc["a"], sc["b"]):
            if sc["turns"].get(who["cid"], 0) > floor_:
                sc["turns"][who["cid"]] = floor_
    else:
        print(f"[scene] walk number {sc.get('walks')} of this talk: no "
              f"further turns for the arrival")
    extra_sentence = ""
    try:
        scene_cids = {sc["a"]["cid"], sc["b"]["cid"]}
        if sc.get("sess") and hasattr(sc["sess"], "members"):
            scene_cids.update(sc["sess"].members or ())
        awake_others = _awake_others_in_room(conn, sc["room"], scene_cids, locations,
                                             now_min, player_id)
        if awake_others:
            who = _join_names([x["name"] for x in awake_others])
            m = _main()
            dests = []
            if m and hasattr(m, "_destinations_for"):
                try:
                    if hasattr(m, "character_locations") and isinstance(m.character_locations, dict):
                        m.character_locations.setdefault(w["leader"], sc["room"])
                    dests = m._destinations_for(conn, w["leader"]) or []
                except Exception as exc:
                    print(f"[scene] destinations lookup skipped: {exc}")
                    dests = []
            if sc.get("date") and int(sc.get("walks") or 0) >= 1:
                dests = []
            from db import sneak_state
            if not dests and not (sc.get("date") and int(sc.get("walks") or 0) >= 1):
                try:
                    for adj in sneak_state._adjacent_rooms(conn, sc["room"]):
                        dests.append({"id": adj, "name": _place_name(conn, adj)})
                except Exception:
                    pass
            places = []
            _seen_p = set()
            for d in dests:
                if d.get("id") and d["id"] not in _seen_p and d.get("name"):
                    _seen_p.add(d["id"])
                    places.append({"id": d["id"], "label": d["name"]})
            alias_of = {rid: f"p{i+1}" for i, rid in enumerate(sorted({p["id"] for p in places}))}

            # BFS door distance from sc["room"]
            dist = {sc["room"]: 0}
            frontier = [sc["room"]]
            d = 0
            while frontier and d < 32:
                d += 1
                nxt = []
                for r in frontier:
                    for adj in sneak_state._adjacent_rooms(conn, r):
                        if adj not in dist:
                            dist[adj] = d
                            nxt.append(adj)
                frontier = nxt

            empty_candidates = [
                p for p in places
                if p["id"] != sc["room"]
                and p["id"] not in (sc.get("refused_rooms") or [])
                and _is_room_empty(conn, p["id"], scene_cids, locations, now_min, player_id)
            ]
            empty_candidates.sort(key=lambda p: (dist.get(p["id"], 999999), p["id"]))
            if empty_candidates:
                nearest = empty_candidates[0]
                empty_str = f"{nearest['label']} [{alias_of[nearest['id']]}]"
                extra_sentence = f"You are not alone here: {who}. {empty_str} stands empty, if you would rather be."
            else:
                extra_sentence = f"You are not alone here: {who}."
        else:
            can_bar_door = False
            try:
                from db import door_locks, door_state, sneak_state
                for adj in sneak_state._adjacent_rooms(conn, sc["room"]):
                    for cid in (w["leader"], w["follower"]):
                        facts = door_locks.door_facts(conn, sc["room"], adj, now_min, locations, cid, sc["room"])
                        if facts.get("can_bar"):
                            mine = None
                            try:
                                mine = door_state.peek(conn, sc["room"], adj, now_min)
                            except Exception:
                                mine = None
                            if not (mine and mine.get("state") == "bolted"):
                                can_bar_door = True
                                break
                    if can_bar_door:
                        break
            except Exception as exc:
                print(f"[scene] door bar check skipped: {exc}")
            if can_bar_door:
                extra_sentence = "The door can be barred from this side, if you want no one walking in."
    except Exception as exc:
        print(f"[scene] arrival note enrichment skipped: {exc}")
        extra_sentence = ""

    # Each of them is told, on their own next turn, that the walk is over.
    sc["arrived_note"] = {"place": w["name"],
                          "owed": [w["leader"], w["follower"]],
                          "extra": extra_sentence}
    try:
        sc["bystanders"] = _street_ears(conn, sc, _bystanders(
            conn, locations, sc["room"], sc["a"]["cid"], sc["b"]["cid"]),
            locations)   # Towns B4: a street's ears are its earshot
    except Exception:
        pass
    leader = sc["a"] if sc["a"]["cid"] == w["leader"] else sc["b"]
    follower = sc["b"] if leader is sc["a"] else sc["a"]
    print(f"[scene] {leader['name']} and {follower['name']} come into "
          f"{w['name']}")
    _file_walk_narration(
        conn, sc, leader["cid"],
        f"*{_lord_name(conn, leader, player_id)} and "
        f"{_lord_name(conn, follower, player_id)} come into {w['name']}.*",
        f"*{leader['name']} and {follower['name']} come into {w['name']}.*",
        locations, player_id, now_min)
    return "scene:arrived"


def _holds_chaste(conn, cid):
    """Does `cid` hold Chaste among values, visible or hidden traits?"""
    held = set()
    for col in ("values", "visible_traits", "hidden_traits"):
        try:
            r = conn.execute(f"MATCH (c:Character {{id: $id}}) RETURN c.{col}",
                             {"id": cid})
            if r.has_next():
                held |= set(r.get_next()[0] or [])
        except Exception:
            pass
    return "Chaste" in held


def _consent_ctx(conn, sc, player_id, need_hold=True):
    """THE GATES BEFORE ANYONE IS ASKED (bf1107b P3). -> {"a","b","ac","bc","sess"} when the
    pair may be put the question, else None (and why is printed where it is news).

    The PRE-gates (kept from bf1107 B-SCENE-1/3): a proposition between two NPCs; the pair
    stand in an INTIMATE hold (they got as far as be_intimate) and neither declined an
    intimacy deed in this talk. The HARD gates (server, never the model's to waive): the minor
    fence (contact_engine.romance_barred - a minor or an unknown age bars it); each one's
    orientation runs toward the other's gender (virtues.orientation_ok, both ways); and,
    unless openly bound or lovers, neither is Chaste. No new kin gate: the live lie_together
    has none."""
    if sc.get("tone") != "proposition" or len(members(sc)) != 2:
        return None
    sess = sc["sess"]
    if getattr(sess, "has_player", False):
        return None
    a, b = sc["a"], sc["b"]
    ac, bc = a["cid"], b["cid"]
    if player_id and player_id in (ac, bc):
        return None
    from db import handshake
    held = handshake.shared_bind(ac, bc)
    # need_hold=False (user 11-08, _moment_step): the proposition's last line is where the
    # seeker may OFFER be_intimate, so the pair need not be in the hold yet.
    if need_hold and (not held or (held.get("nature") or "tender") != "intimate"):
        return None
    if "|".join(sorted((ac, bc))) in (getattr(sess, "intimacy_declined", None) or ()):
        print(f"[scene] end-of-scene consent not asked: {a['name']} and "
              f"{b['name']} already declined")
        return None
    why = intimacy_bar(conn, ac, bc)
    if why is not None:
        print(f"[scene] end-of-scene consent: {a['name']} and "
              f"{b['name']} do not lie together ({why})")
        return None
    return {"a": a, "b": b, "ac": ac, "bc": bc, "sess": sess}


def intimacy_bar(conn, ac, bc):
    """THE HARD GATES of an intimacy between `ac` and `bc` (server, never the model's to
    waive), moved out of _consent_ctx so the voiceless understudy (idle_engine
    _propose_intimacy, W4.5 G#36) asks the very same ones: the minor fence
    (contact_engine.romance_barred - a minor or an unknown age bars it); each one's
    orientation runs toward the other's gender (virtues.orientation_ok, both ways); and,
    unless openly bound or lovers, neither is Chaste. No kin gate (user U1, 12-02: adult
    kin are decided by attraction alone). -> the why, or None when nothing bars it."""
    from db import contact_engine as ce, lovers, virtues
    why = None
    if ce.romance_barred(conn, ac, bc):
        why = "a minor (or an unknown age) is party to it"
    if why is None:
        ga, sa = lovers._char_info(conn, ac)
        gb, sb = lovers._char_info(conn, bc)
        if not (virtues.orientation_ok(sa, ga, gb)
                and virtues.orientation_ok(sb, gb, ga)):
            why = "orientation runs the other way"
    if why is None and not (
            lovers.openly_bound(conn, ac, bc)
            or lovers._has_edge(conn, "IS_LOVER", ac, bc)):
        if _holds_chaste(conn, ac) or _holds_chaste(conn, bc):
            why = "a chaste soul, and no tie between them"
    return why


def _consent_mechanical_for(conn, me, other, now_min):
    """THE FALLBACK, one soul's side (bf1107b P3: the server's old decision, used only when
    there is no model, the call failed or the answer was illegal): attraction above zero
    toward the other, and contact_engine.consent_mechanical for lie_together."""
    from db import contact_engine as ce, lovers
    return bool(lovers._edge_score(conn, "ATTRACTION_TO", me, other) > 0
                and ce.consent_mechanical(conn, me, other, "lie_together", now_min))


def _budget_consent(conn, sc, locations, player_id, now_min, verdict=None):
    """THE END-OF-SCENE CONSENT STEP (bf1107 B-SCENE-1/3; user: "if they run
    out of lines, the last line should simply be the server asking both of
    them if they want to be intimate so the seek intimacy can be satisfied or
    not"). Called ONLY where a proposition scene ends because its turn budget
    ran out (_advance_gen) - and by close() for a consent in flight that must
    fall back - so a scene cut off by the lord, a timeout or a failed walk
    never couples anyone.

    bf1107b P3 (user 11-07: "End of scene, I don't think it should be server,
    that should be the fall back, it should be a model decision"): the gates
    above are `_consent_ctx`; the DECISION is each soul's own, from
    `verdict` ({cid: {"choice","finish","reason"} | None}, the answers of
    db/scene_consent's two model calls, which ride the scene job). A soul
    with no answer (no model, a failed call, an illegal reply) is decided by
    the old mechanical rule (`_consent_mechanical_for`). Both yes ->
    handshake.settle (-> _settle_lie_together) so lovers.on_intimacy, the
    intimacy traits, the eyeshot record and the conception roll at close all
    run; the nature is never set by hand. The man's finish/withdraw is kept
    on the hold for bind_gate.close_couplings. Each model decision goes to
    the decision ledger with the soul's own reason. -> True when coupled."""
    try:
        if sc.get("consent_settled"):
            return False          # bf1107b r2: decided once - close() must not run it again
        sc["consent_settled"] = True
        ctx = _consent_ctx(conn, sc, player_id)
        if ctx is None:
            return False
        a, b, ac, bc, sess = ctx["a"], ctx["b"], ctx["ac"], ctx["bc"], ctx["sess"]
        from db import handshake
        verdict = verdict or {}
        man = None
        try:
            from db import bind_gate as _bg_man
            man = _bg_man.coupling_man(conn, [ac, bc])
        except Exception:
            pass
        yes = {}
        finish = None
        for me, other in ((ac, bc), (bc, ac)):
            ans = verdict.get(me)
            if ans and ans.get("choice") in ("yes", "no"):
                yes[me] = ans["choice"] == "yes"
                if me == man and yes[me]:
                    finish = ans.get("finish")
                try:
                    from db import decisions
                    them = b if me == ac else a
                    decisions.record(
                        conn, me,
                        "consented_to_intercourse" if yes[me] else "refused_intercourse",
                        {"with": them["name"], "finish": ans.get("finish")},
                        reason=ans.get("reason") or "")
                except Exception as exc:
                    print(f"[scene] the consent decision was not kept for {me}: {exc}")
            else:
                yes[me] = _consent_mechanical_for(conn, me, other, now_min)
        if not (yes.get(ac) and yes.get(bc)):
            print(f"[scene] end-of-scene consent: {a['name']} and "
                  f"{b['name']} do not lie together (one of them says no)")
            return False
        res = handshake.settle(
            conn, "lie_together",
            {"id": ac, "name": a["name"], "roles": []},
            {"id": bc, "name": b["name"], "roles": []}, True, now_min,
            locations=locations, player_id=None, sess=sess,
            rolled=sess.bed_rolled_with, by="scene", tag="scene")
        if not res.get("done"):
            print(f"[scene] end-of-scene consent: the lie_together did not "
                  f"settle ({res.get('line')})")
            return False
        if finish in ("finish", "withdraw"):
            # bf1107b P3: the man's own choice rides the hold to its end.
            try:
                from db import idle_engine as _ie_fin
                for _c in (ac, bc):
                    _e = _ie_fin._held_poses.get(_c)
                    if _e is not None:
                        _e["finish"] = finish
            except Exception as exc:
                print(f"[scene] the man's choice was not kept: {exc}")
        print(f"[scene] end-of-scene consent: {a['name']} and {b['name']} "
              f"both agree - they lie together")
        try:
            _file_walk_narration(conn, sc, ac, res.get("line") or "",
                                 res.get("line") or "", locations, player_id,
                                 now_min)
        except Exception as exc:
            print(f"[scene] the consent line went unfiled: {exc}")
        return True
    except Exception as exc:
        print(f"[scene] end-of-scene consent skipped: {exc}")
        return False


def _intimacy_offer(sc, mo=None):
    """The intimacy offer (be_intimate / lie_together) held between the pair, as
    (target_cid, offer), or (None, None). With `mo`, only one the seeker made."""
    from db import handshake
    ids = (sc["a"]["cid"], sc["b"]["cid"])
    for tgt, off in list(handshake._offers(sc["sess"]).items()):
        if (off and tgt in ids and off.get("actor_cid") in ids
                and off.get("actor_cid") != tgt
                and off.get("verb") in ("be_intimate", "lie_together")
                and (mo is None or off.get("actor_cid") == mo["seeker"])):
            return tgt, off
    return None, None


def _moment_step(conn, sc, locations, player_id, now_min, ai_client, split):
    """THE PROPOSITION'S LAST LINES (user 11-08: "Consent should always be an LLM question
    through the parley dialogue prompt ... the other accepts through the LLM like a normal
    offer chip"). Called where a talk's turn budget has run out (both sites of `_advance_gen`).
    -> "granted" (one more line was given: the caller returns without closing),
       "done" (the moment is over and nobody couples here: the caller closes),
       "fallback" (no model path: the caller runs the old mechanical `_budget_consent`).

    On the model path a proposition scene that passes `_consent_ctx`'s gates gives the SEEKER
    (`sc["a"]`, who opened it) ONE more line under PROPOSITION_MOMENT (`_told_budget`). If
    that line left an intimacy offer held for the other (handshake.hold_offer, the same path
    as any mid-scene offer), the OTHER gets ONE more line under PROPOSITION_ANSWER and
    answers it through the normal offer path, whose settle does the rest. No offer, no
    coupling. Stages are kept on `sc["moment"]`, so each is granted once; `consent_settled`
    is set at once so close() never runs the mechanical rule over a talk whose souls were
    asked in words.

    A pair with no hold can only offer be_intimate (lie_together needs the hold standing). So
    when that offer is ACCEPTED between a man and a woman who still pass the gates, there is
    ONE more round (the seeker may now offer intercourse, the other answers): two rounds in
    all, never a third. An offer already held when the lines run out (the last regular line
    made it) starts straight at its target's answer."""
    try:
        mo = sc.get("moment")
        cap1 = max(0, int(sc.get("max_turns") or MAX_TURNS_EACH) - 1)
        if mo is None:
            from db import scene_consent
            if not (split and ai_client is not None
                    and scene_consent.model_available(ai_client)):
                return "fallback"
            if sc.get("consent_settled") or sc.get("walk") or sc.get("consent_asked"):
                return "fallback"
            # decided here whatever follows: close() never runs the dice over this talk.
            sc["consent_settled"] = True
            ctx = _consent_ctx(conn, sc, player_id, need_hold=False)
            if ctx is None:
                return "done"       # gated out (and said why): nobody couples
            tgt, off = _intimacy_offer(sc)
            if off is not None:
                # the last regular line already made the offer: its target answers now.
                sc["moment"] = {"stage": "answer", "seeker": off["actor_cid"],
                                "other": tgt, "round": 1, "verb": off["verb"]}
                sc["turns"][tgt] = cap1
                print(f"[scene] the moment: {off.get('actor_name')}'s offer is already "
                      f"held; the other answers it")
                return "granted"
            sc["moment"] = {"stage": "seeker", "seeker": ctx["ac"],
                            "other": ctx["bc"], "round": 1}
            sc["turns"][ctx["ac"]] = cap1
            print(f"[scene] the moment: {ctx['a']['name']} may offer {ctx['b']['name']} "
                  f"one more line")
            return "granted"
        if mo.get("stage") == "seeker":
            tgt, off = _intimacy_offer(sc, mo)
            if (off is not None and tgt == mo["other"]
                    and (mo.get("round", 1) == 1 or off.get("verb") == "lie_together")):
                mo["stage"] = "answer"
                mo["verb"] = off.get("verb")
                sc["turns"][mo["other"]] = cap1
                return "granted"
        elif (mo.get("stage") == "answer" and mo.get("round", 1) == 1
              and mo.get("verb") == "be_intimate"):
            # the answer line is spoken. Accepted (the hold now stands), a man and a woman,
            # the gates still passing: the seeker's second and last moment.
            from db import handshake
            if (handshake.opposite_sex(conn, sc["a"]["cid"], sc["b"]["cid"])
                    and _consent_ctx(conn, sc, player_id) is not None):
                mo["stage"] = "seeker"
                mo["round"] = 2
                sc["turns"][mo["seeker"]] = cap1
                print("[scene] the moment: the hold stands - one more round")
                return "granted"
        mo["stage"] = "done"
        return "done"
    except Exception as exc:
        print(f"[scene] the moment step failed: {exc!r}")
        return "done" if sc.get("moment") else "fallback"


def _end_of_talk_gen(conn, sc, locations, player_id, now_min, ai_client, split):
    """The two budget-exhaustion sites of `_advance_gen`: -> True when a last line was granted
    (return without closing), else the mechanical fallback has run if it was due."""
    st = _moment_step(conn, sc, locations, player_id, now_min, ai_client, split)
    if st == "granted":
        return True
    if st == "fallback":
        _budget_consent(conn, sc, locations, player_id, now_min, verdict=None)
    return False


def _consent_gen(conn, sc, locations, player_id, now_min, ai_client, split):
    """NO LONGER CALLED ON THE MODEL PATH (user 11-08: consent is the souls' own answer to an
    offer in the talk - `_moment_step`); kept with db/scene_consent.py for its probe.

    THE SCENE'S LAST LINE, asked of the souls themselves (bf1107b P3), as a generator the
    two budget-exhaustion sites of `_advance_gen` `yield from`. On the pulse pipeline
    (`split`) with a model up, it yields a ConsentRequest - the scene job runs the two model
    calls on the background slot, never a free thread - and resumes with their answers on the
    request thread; the settle is `_budget_consent`'s. Anywhere else (the synchronous
    driver, no model, SOVEREIGN_NO_LLM, a consent already asked once and dropped as a corpse)
    the old mechanical decision is the answer. A job the world has moved on from (the lord
    joined, a soul walked off) is discarded at commit by `_stale_reason` and never gets here:
    nobody is coupled."""
    verdict = None
    try:
        from db import scene_consent
        if (split and ai_client is not None and not sc.get("consent_asked")
                and scene_consent.model_available(ai_client)):
            ctx = _consent_ctx(conn, sc, player_id)
            if ctx is None:
                return          # gated out (and said why): never asked, nothing to fall back to
            if ctx is not None:
                payloads, man = scene_consent.build_payloads(
                    conn, sc, ctx["ac"], ctx["bc"], locations)
                sc["consent_asked"] = True
                req = scene_consent.ConsentRequest(
                    ai_client, payloads, man, ctx["ac"], ctx["bc"])
                try:
                    verdict = yield req
                except Exception as exc:
                    print(f"[scene] the consent call failed: {exc!r}")
                    verdict = None
    except GeneratorExit:
        raise
    except Exception as exc:
        print(f"[scene] the consent request was not made: {exc!r}")
    _budget_consent(conn, sc, locations, player_id, now_min, verdict=verdict)


def _advance_gen(conn, fort_id, locations, roster, player_id, events_out,
                 ai_client, now_min, split=False, clock=None):
    """One line of the conversation, if one is due, as a GENERATOR whose return
    value is the short verdict string. Never call it directly: `advance` drives
    it synchronously, `advance_prepare` / `advance_commit` drive it in the two
    halves a pulse apart.

    The generator yields exactly once, and only when `split` is set: a GenRequest
    (parley_turn.resolve_turn_steps), at the dialogue model call. Everything
    before that yield is the PREPARE half - pick the speaker, the guards, the
    cast, the earshot, the told budget, the whole prompt's database reads - and
    runs on the request thread. Everything after it is the COMMIT half - the
    turn's own bookkeeping, the closed-under-us and echo guards, the counters,
    the heard flags, the walk's judgement - and runs on the request thread too,
    resumed with the model's answer. The reasoning slot is forbidden the
    database, so the model call alone is what leaves the thread. With `split`
    unset it never yields (resolve_turn drives the call inline) and this is the
    old `advance`, line for line.

    `clock` ({"now_min"}), set by the committer, carries the world's minute AT
    COMMIT: a line is heard at the moment it lands, not at the moment its prompt
    was built a pulse before (the lane log's minute, the scene's timeout).
    """
    if not _scene:
        return None
    sc = _scene
    sc["last_now_min"] = now_min
    max_turns = int(sc.get("max_turns") or MAX_TURNS_EACH)
    walking = bool(sc.get("walk"))

    # It ends when they are no longer together, when they have said their fill,
    # or when it has simply gone on too long.
    #
    # NOT WHILE THEY WALK: two souls crossing the keep on the scene's own say-so
    # stand in different rooms by design (the leader a step ahead), and "they
    # parted" is not what happened. Their turns do not tick on the road either -
    # the spent-turns check waits until they have arrived (and arrival tops the
    # budget up). The timeout below still runs: it counts game minutes, which
    # is all the walking costs.
    #
    # A CAST OF MORE THAN TWO (phase 4): the talk is held in the room most of
    # its members stand in, and one who has walked off LEAVES it (`_depart`)
    # while two or more remain - for a pair this is the old "they parted".
    if not walking:
        _verdict = _sort_the_cast(conn, sc, locations)
        if _verdict:
            return _verdict
    if now_min - sc["opened_min"] > SCENE_MAX_MIN:
        close("the hour grew late")
        return "scene:timeout"
    if not walking and all(int(sc["turns"].get(w["cid"], 0)) >= max_turns
                           for w in members(sc)):
        # user 11-08: the seeker's last line and the answer to it are TALK (_moment_step);
        # the server only falls back (no model).
        if _end_of_talk_gen(conn, sc, locations, player_id, now_min,
                            ai_client, split):
            return "scene:moment"
        close("said their fill")
        return "scene:spent"
    if _player_parleying_with_them():
        # The lord has drawn them both into his own parley. Their conversation is
        # his now; the banter loop carries it from here.
        close("the lord joined them")
        return "scene:handed-to-parley"
    m = _main()
    _pmembers = set(getattr(m, "active_parley_members", None) or []) if m else set()
    # (earshot P1b review) One he has HAILED is his too: a shout brings her across the street
    # (up to half a minute's walk) and she must not keep talking, or walk her scene indoors,
    # on the way. The hold lives only until the parley opens or is let go (idle_engine).
    try:
        import time as _t_hl
        from db import idle_engine as _ie_hl
        _now_hl = _t_hl.monotonic()
        _pmembers |= {c for c, dl in list(_ie_hl._hailed.items()) if dl > _now_hl}
    except Exception:
        pass
    if _pmembers & set(member_cids(sc)):
        # The lord drew ONE of them into his own audience (no engage path
        # checks the background scene, so this is THE guard): a soul cannot
        # hold two conversations at once — their talk yields, with grace.
        # (With three or more speaking, those he took LEAVE and it goes on.)
        _verdict = _lord_took(conn, sc, _pmembers)
        if _verdict:
            return _verdict
    if walking:
        return _walk_tick(conn, sc, locations, player_id, now_min)
    if not sc.get("threshold"):   # bf1107b P4: the door talk's room is the lord's, fixed
        sc["room"] = locations.get(sc["a"]["cid"]) or sc["room"]

    # Whose turn (phase 4): whoever has spoken LEAST recently, never the one
    # who just spoke unless nobody else can; the mover opens; a joiner owed her
    # first line speaks before anyone (`_pick_speaker`). With two in the cast
    # this is the old alternation, and the guard the old comment here told of
    # (an out-of-turns swap handing the floor straight back to whoever just
    # held it - two lines running under one name) is in the picker's pool.
    speaker, other = _pick_speaker(sc, max_turns)
    if speaker is None:
        # user 11-08: the seeker's last line and the answer to it are TALK (_moment_step);
        # the server only falls back (no model).
        if _end_of_talk_gen(conn, sc, locations, player_id, now_min,
                            ai_client, split):
            return "scene:moment"
        close("said their fill")
        return "scene:spent"

    if m is None or ai_client is None:
        close("no voice to speak with")
        return "scene:no-llm"

    # The OPENING is spoken, not discarded (scene hardening M4): the mover
    # crossed the keep rehearsing these words — their first line IS them.
    # Seeded mechanically (no LLM): history, witnesses, the ear, the beat,
    # the monitor row and the voiced-name scan all land exactly as for a
    # generated line (the monitor used to skip it, so the reply showed
    # before the words it answered).
    if not sc["sess"].history and (sc.get("opening") or "").strip() \
            and speaker["cid"] == sc["a"]["cid"]:
        return _speak_opening(conn, sc, speaker, sc["opening"], now_min,
                              locations, player_id)
    # A JOINER'S FIRST WORDS, owed the floor (phase 4): her decision's
    # `opening`, spoken through the same mechanical path - no model call, so
    # not held for the lord's own turn either.
    _join_line = (sc.get("join_openings") or {}).get(speaker["cid"])
    if _join_line and speaker["cid"] in (sc.get("join_next") or ()):
        return _speak_opening(conn, sc, speaker, _join_line, now_min,
                              locations, player_id, refresh_ears=True)

    # HIS OWN TURN IS BEING GENERATED: this line would start an LLM call into
    # the gap, on the one GPU his reply is being written on. Skip - nothing is
    # consumed, no turn is counted, the scene is exactly as it was - and the
    # next pulse asks again. (The mechanical opening above needs no model and
    # is not held; a call already RUNNING is never interrupted.)
    if _lord_turn_inflight():
        return "scene:yield"

    import parley_turn as _pt
    cast = members(sc)
    ids = {w["cid"] for w in cast}
    _p, all_db = m.fetch_characters(conn, scene_ids=ids)
    pair = [c for c in all_db if c["id"] in ids]
    if len(pair) != len(ids):
        # NAME who fell out of the cast, or this line is unattributable: the
        # cast query filters the dead and the placeholder-thin, and open_scene
        # now bars the thin at the door — so anyone missing here died, or was
        # un-materialized under us, mid-sentence.
        got = {c["id"] for c in pair}
        gone = [w for w in cast if w["cid"] not in got]
        lost = ", ".join(w["name"] for w in gone) or "someone"
        print(f"[scene] {lost} is no longer in the cast (dead, or a sheet "
              f"that vanished) — the talk cannot go on")
        # Three or more speaking: the gone are struck from the cast and the
        # rest talk on; with two (or too few left) the talk closes.
        if gone and len(cast) - len(gone) >= 2:
            for w in gone:
                _depart(conn, sc, w["cid"], "no longer in the cast",
                        remember=False)
            return "scene:lost-member"
        close("one of them is gone")
        return "scene:lost"
    npc_dict = {c["id"]: c for c in pair}
    winner = npc_dict[speaker["cid"]]
    actor = npc_dict[other["cid"]]

    # The previous line is what the speaker is answering. On the opening turn
    # there is nothing to answer — the mover simply speaks.
    last = sc["sess"].history[-1][1] if sc["sess"].history else (sc["opening"] or "")
    sc["sess"].members.update(ids)
    _qc = sc.get("question_ctx")
    if _qc:     # CASES C7b: only the one asked carries the case + topic (his testimony block); the hearers
        try:    # are the officer and the lord when he is by (parley_turn's testify gate reads question_ctx)
            sc["sess"].question_ctx = _qc
            # the witness carries the testimony block only until he has answered once (parley_turn latches it)
            sc["sess"].ask_matter = (_qc["case_id"] if speaker["cid"] == _qc["witness"]
                                     and not _qc.get("answered") else None)
            sc["sess"].ask_topic = _qc["topic"]
            _qc["ears"] = [_qc["officer"]] + ([_qc["lord"]] if _player_sees(
                locations, player_id, conn, [speaker["cid"]]) else [])
        except Exception as exc:
            print(f"[scene] question context skipped: {exc}")

    # A name given mid-scene is a label earned (F3): while any side still
    # reads the other as a coat and a bearing, re-ask the ledger each line
    # so an introduction unmasks the very next prompt.
    try:
        sc["labels"] = _label_maps_for(conn, members(sc))
        sc["sess"].label_maps = sc["labels"]
    except Exception:
        pass

    # A date's directive is per-SOUL and scene-stable: the courter is handed
    # their suit, the courtee their situation, each on their own cached side.
    # A toned scene (talk/meet/confront) hands each side its own directive
    # the same way — and a confrontation carries the grievance itself.
    extra = None
    if sc.get("date"):
        extra = sc["date"]["directives"].get(speaker["cid"])
    elif sc.get("tone_extra"):
        extra = sc["tone_extra"].get(speaker["cid"])
        if extra and sc.get("tone") == "confront" and sc.get("reason") \
                and speaker["cid"] == sc["a"]["cid"]:
            extra = f"{extra} The wrong at issue: {sc['reason']}."
    # A JOINER (join_talk) is neither the mover nor the one approached: the
    # tone's two directives would misfit her (a confrontation's mover text
    # would make her the accuser). She gets her own, scene-stable like theirs.
    if extra is None and any(j.get("cid") == speaker["cid"]
                             for j in (sc.get("joiners") or ())):
        extra = JOINER_DIRECTIVE

    # NOT A SPEECH. A scene line goes through the same builder a parley turn
    # does, and that prompt said nothing whatever about length — the only
    # limit on it was the 900-token runaway backstop. Here that costs more
    # than it does in a parley: a line the lord hears is hung over a head as
    # a bubble, so a turn that runs five sentences hands him a wall of text
    # (Earth 2026-09-16, when it also billed him a minute). The shape now
    # lives at the TAIL of the prompt in run_dialogue_generation ("A SCENE,
    # NOT A SPEECH", background lane only), where the model reads hardest;
    # a mid-prompt clause here lost to the output guidelines below it.

    # WHO ELSE IS STANDING HERE. Recomputed every turn, never trusted from
    # the opening: a talk runs for many minutes and the room fills and empties
    # around it. Told nothing, the model speaks as though the room were empty,
    # which is how a proposition landed in front of a handmaid.
    if locations:
        sc["bystanders"] = _ears_now(conn, sc, locations)
    _by_list = [w for w in (sc.get("bystanders") or []) if w.get("cid") and w.get("name")]
    if _by_list:
        _faces_by = faces_seen_by(conn, speaker["cid"], [w["cid"] for w in _by_list])
        if (_ears := ", ".join(label_list([_faces_by.get(w["cid"], {"label": w["name"], "known": True}) for w in _by_list]))):
            _earshot = " Within earshot, and hearing every unwhispered word: " + _ears + "."
            extra = (extra + _earshot) if extra else _earshot.lstrip()
    if extra and (_vm_ex := (sc.get("labels") or {}).get(speaker["cid"]) or {}):
        try:
            from db import name_knowledge as _nk_ex
            if (_pairs_ex := [(k, v) for k, v in _vm_ex.items() if k and v and k != v]): extra = _nk_ex._sub_names(extra, _pairs_ex)
        except Exception: pass

    # WAS HE IN THE ROOM FOR THIS LINE. Asked ONCE, before the call: the LLM
    # takes real seconds and he may walk out during them, but the line belongs
    # to the moment it was spoken into.
    _seen_now = _player_sees(locations, player_id, conn, [speaker["cid"]])

    # THE INVITED SOUL IS TOLD (the walk, module docstring): while the OTHER
    # soul's proposal is pending, this turn's volatile tail carries the fixed
    # invitation - never the cached system prompt. Named as THIS soul's eyes
    # know the asker (a stranger is a described figure).
    _walk_note = None
    _prop = sc.get("proposal")
    if _prop and _prop.get("by") != speaker["cid"] and _two_hander(sc):
        _asker = sc["a"] if sc["a"]["cid"] == _prop["by"] else sc["b"]
        _vm_w = (sc.get("labels") or {}).get(speaker["cid"]) or {}
        _walk_note = WALK_INVITE.format(
            leader=_vm_w.get(_asker["name"], _asker["name"]),
            place=_prop.get("name") or "there")
        # A HELD PAIR (plans/walk-together.md): WALK_INVITE is the user's
        # fixed text and stays as written; the hold's consequence follows it.
        try:
            from db import idle_engine as _ie_wi
            if _asker["cid"] in _ie_wi.walking_hold_partners(speaker["cid"]):
                _walk_note += WALK_INVITE_HELD
        except Exception as _wix:
            print(f"[scene] held walk note skipped: {_wix}")
    _arr = sc.get("arrived_note")
    if _arr and speaker["cid"] in (_arr.get("owed") or []):
        _other = sc["b"] if sc["a"]["cid"] == speaker["cid"] else sc["a"]
        _vm_a = (sc.get("labels") or {}).get(speaker["cid"]) or {}
        _walk_note = (_walk_note or "") + WALK_ARRIVED.format(
            other=_vm_a.get(_other["name"], _other["name"]),
            place=_arr.get("place") or "there")
        if _arr.get("extra"):
            _walk_note = _walk_note.rstrip("\n") + " " + _arr["extra"] + "\n"
        _arr["owed"] = [c for c in _arr["owed"] if c != speaker["cid"]]
        if not _arr["owed"]:
            sc["arrived_note"] = None

    # THE WALK SHE IS ALREADY PART OF (bugs-1124 P4): her live lane (walk
    # together, summoned, lead...) from idle_engine.walk_state_of. The words
    # are dialogue_dynamic_prompts' DYN_WALK_* (empty = no line).
    try:
        from db import idle_engine as _ie_ws
        import dialogue_dynamic_prompts as _ddp_ws
        _ws = _ie_ws.walk_state_of(speaker["cid"])
        if _ws and _ws.get("dest") and not _ws.get("dest_name"):
            _ws["dest_name"] = _ie_ws._room_name_str(conn, _ws["dest"]) or ""
        if _ws:
            _o_ws = sc["b"] if sc["a"]["cid"] == speaker["cid"] else sc["a"]
            _vm_ws = (sc.get("labels") or {}).get(speaker["cid"]) or {}
            _wl = _ddp_ws.walk_line(
                _ws, _vm_ws.get(_o_ws["name"], _o_ws["name"])
                if _ws.get("partner") == _o_ws["cid"] else "")
            if _wl:
                _walk_note = (_walk_note or "") + _wl + "\n"
    except Exception as _wsx:
        print(f"[scene] walk state note skipped: {_wsx}")

    # A SHUT DOOR, told once: the next speaker after a barred walk hears it on
    # the volatile tail, then it is gone.
    _bar = sc.get("barred_note")
    if _bar:
        _walk_note = (_walk_note or "") + _bar
        sc["barred_note"] = None
    try:
        from db import body_truth as _bt_sp
        if (_rm_sp := sc.get("room")):
            _tr_sp, _ = _bt_sp.resolve_room(conn, _rm_sp, [speaker["cid"], other["cid"]], now_min, sess=sc["sess"], locations=locations, write=False)
            if (_cue_sp := _bt_sp.proximity_cues(_tr_sp, speaker["cid"]).get(other["cid"], "")):
                _onm_sp = ((sc.get("labels") or {}).get(speaker["cid"]) or {}).get(other["name"], other["name"])
                _walk_note = (_walk_note or "") + f"SPATIAL NOTE: {_onm_sp} is {_cue_sp}.\n"
    except Exception: pass

    # THE BUDGET IS TOLD (BUDGET_FIRST / _LEFT / _LAST): this speaker's lines in
    # the talk, off the scene's real counters. A SEPARATE keyword from the
    # walk's scene_note, which stays pure walk text - resolve_turn folds the two
    # into the one volatile turn note. Never `extra` (system_extra): that rides
    # the cached side and a count that changes every turn would break the slot's
    # prefix.
    _budget = _told_budget(sc, speaker["cid"])

    # THE ROOM'S PEOPLE ARE IN ITS CAST OF THE PRESENT (W4.1, orchestrator 12-02): the scene
    # already tells the model who stands within earshot (above); with `all_chars` the pair
    # alone, the deed menu offered no one else, so an `invite` (and a give, a touch) of a
    # bystander could never be chosen. The speakers stay the members (`pair`); the lord is
    # never in this list (his own acts are his, and the invite branch refuses him anyway).
    _by_ids = ({w["cid"] for w in (sc.get("bystanders") or ()) if w.get("cid")}
               - set(ids) - {player_id})
    _present = list(pair)
    if _by_ids:
        try:
            _pb, _by_db = m.fetch_characters(conn, scene_ids=_by_ids)
            _present += [c for c in _by_db if c["id"] in _by_ids]
        except Exception as exc:
            print(f"[scene] bystanders not cast as present: {exc}")
    _rt_args = (
        m, conn, ai_client, None, pair, npc_dict, _present,
        winner, {"bid": 10, "interrupt": False, "motive": "Two of them, talking."})
    _rt_kw = dict(
        actor=(actor if sc["sess"].history else None),
        source_text=(last if sc["sess"].history else None),
        trade_side_effects=False, full_brackets=False,
        # W4.1: the souls act on the room (door, command, farewell) and ask
        # others in (seated below through `can_join`). The ONLY caller that
        # passes it: the absent council's debate keeps its acts dropped.
        scene_acts=True,
        sniff_acts=True,                 # they may end up in bed; a child may come of it
        sess=sc["sess"], system_extra=extra, tag="scene")
    # Passed only when there is one, so a stand-in resolve_turn without the
    # keyword still works.
    if _walk_note:
        _rt_kw["scene_note"] = _walk_note
    if _budget:
        _rt_kw["budget_note"] = _budget
    if split:
        # THE SEAM: the prepare half ends here; the model call is the pipeline's.
        turn = yield from _pt.resolve_turn_steps(*_rt_args, **_rt_kw)
        if clock and clock.get("now_min") is not None:
            now_min = clock["now_min"]    # the world as it stands at commit
            sc["last_now_min"] = now_min
        # WAS HE IN THE ROOM FOR THIS LINE: asked once, before the call, in the
        # synchronous run, where the call is seconds long. On the pipeline the
        # line LANDS a pulse after its prompt was built, and it is heard where
        # and when it lands - so it is asked again here.
        _seen_now = _player_sees(locations, player_id, conn, [speaker["cid"]])
    else:
        _TURN_TLS.in_scene_gen = True
        try:
            turn = _pt.resolve_turn(*_rt_args, **_rt_kw)
        finally:
            _TURN_TLS.in_scene_gen = False

    # resolve_turn appended this turn's entries to `sess.history` ITSELF, and
    # the line below may yet be dropped (echo, fallback speech, a scene closed
    # under it) while the history has already grown. So the history's flags
    # are topped up to its REAL length here rather than stamped beside a line
    # that may never be appended.
    _top_up_hist(sc, _seen_now, player_id)

    # CLOSED UNDER US. resolve_turn holds the pump for the length of an LLM
    # call, and /api/scene/join closes the scene EAGERLY on the request
    # thread — so a line generated for a talk between two people can come
    # back to find the lord already standing in it (Earth 2026-09-09: the
    # scene closed at 14:11, the STM was written, and thirteen seconds later
    # Groa's answer to Godgifu was logged as a fresh scene line, its beats
    # played and its prose run through the fetch classifier). That line was
    # spoken to a room the speaker no longer stands in: it goes nowhere.
    if _scene is not sc:
        print(f"[scene] {speaker['name']}'s line came back after the talk "
              f"closed under it — dropped")
        return "scene:closed"
    # The same race through the OTHER doors. /api/chat, a council, a knock:
    # none of them close the scene eagerly — the membership check at the top
    # of this function is the only guard, and it ran BEFORE the LLM call. A
    # lord who addressed one of them mid-line would still get that line
    # surfacing as scene talk. Re-ask the question the top asked.
    _pm = set(getattr(m, "active_parley_members", None) or [])
    if _pm & set(member_cids(sc)):
        _verdict = _lord_took(conn, sc, _pm, speaker=speaker)
        if _verdict:
            print(f"[scene] {speaker['name']}'s line came back after the lord "
                  f"drew one of them into his parley — dropped")
            return _verdict

    sc["turns"][speaker["cid"]] += 1
    _note_spoke(sc, speaker["cid"])

    # THE ANSWER IS AN ACT (Epic C2 part 2, NO REFEREES): the asked soul's own
    # `answer_plot` act commits the recruitment verdict, nothing else does.
    # A 'warn' sends the informer off - the talk ends after this turn's line.
    _warned = False
    _rc = sc.get("recruit_ctx")
    if _rc and speaker["cid"] == _rc.get("asked_id"):
        _do = next((a.get("do") for a in (turn.get("actions") or ())
                    if isinstance(a, dict) and a.get("kind") == "answer_plot"
                    and a.get("ok")), None)
        _said = {"join": "joined", "refuse": "refused", "warn": "informed"}.get(_do)
        if _said:
            try:
                from db import plot_recruit as _pr_ans
                _pr_ans.apply_recruit_answer(
                    conn, _rc, _said, now_min, room_id=sc.get("room") or "",
                    locations=locations, player_id=player_id)
                _warned = (_said == "informed")
            except Exception as exc:
                print(f"[scene] the recruitment answer was not recorded: {exc}")

    # THE ANSWER TO A DEMAND IS AN ACT (Epic C7, NO REFEREES, ruling c7.0 A): the pressed soul's own
    # `comply` / `refuse` act settles it. No act, no answer: the demand stays OPEN (never auto-refused).
    _bmid = sc.get("blackmail_id")
    if _bmid and speaker["cid"] == sc["b"]["cid"]:
        _bmv = next((str(a.get("kind") or a.get("verb")) for a in (turn.get("actions") or ())
                     if isinstance(a, dict) and (a.get("kind") or a.get("verb")) in ("comply", "refuse")
                     and a.get("ok", True) and (not a.get("blackmail_id") or a.get("blackmail_id") == _bmid)), None)
        if _bmv:
            try:
                from db import blackmail as _bm_ans
                _bmres = _bm_ans.settle_response(conn, _bmid, _bmv, now_min)
                if _bmres.get("ok"):
                    sc["blackmail_answer"] = _bmv
            except Exception as exc:
                print(f"[scene] the blackmail answer was not recorded: {exc}")

    line = (turn.get("speech") or "").strip()
    # Did the soul SAY anything? Asked before the echo guard blanks `line`: an
    # echo is a turn that counts for nothing, a deliberately wordless one
    # (allowed since 3e01640) is a beat the alternation must show.
    _spoke = bool(line)
    if line == getattr(m, "FALLBACK_SPEECH", "I cannot find my words."):
        # The realm has no voice (a painter holds the GPU, a reload, a
        # crash): that line is nobody's words. It reaches no ear and counts
        # for nothing — both keep the urge to talk once the model returns,
        # and the close below skips the reckoning (real_lines gates it).
        try:
            from db import idle_engine as _ie
            for who in members(sc):
                n = _ie._note(who["cid"])
                n["urge"] = max(n.get("urge", 0), 3)
        except Exception:
            pass
        close("the words would not come")
        return "scene:voiceless"
    # A PARROT IS NOT A TURN. The small model sometimes answers by quoting the
    # line it was just given back verbatim — the report caught one: a handmaid
    # says "At once, m'lady", and the next turn is that sentence again, in
    # quotation marks, from the other mouth. Two souls saying the same words in
    # a row is never the intended reading, so the echo is dropped and the turn
    # counts for nothing rather than going into the transcript twice.
    # ...against the last line a soul SAID: the walk's narration and a wordless
    # turn's beat sit in `lines` too, and "come into the courtyard" is not an
    # echo of "*they come into the courtyard.*".
    _prev_said = _last_spoken(sc)
    if line and _prev_said:
        def _bare(t):
            return re.sub(r"[^a-z0-9]+", "", str(t).lower())
        _new, _prev = _bare(line), _bare(_prev_said)
        # Containment, not equality. The one caught in play was a PREFIX: the
        # long line was "At once, m'lady. I shall see the tapers trimmed and
        # the hall made ready before the hour is out." and the echo was "At
        # once, m'lady." — different strings, same words, plainly the same
        # breath said twice. The 10-character floor keeps a genuine short
        # answer ("Aye.", "As you will.") from being read as an echo.
        if len(_new) >= 10 and _prev and (_new in _prev or _prev in _new):
            print(f"[scene] {speaker['name']} echoed the line before — dropped")
            line = ""
    if line:
        sc["real_lines"] = int(sc.get("real_lines") or 0) + 1
        sc["lines"].append(line)
        sc["line_by"].append(speaker["cid"])
        sc["line_low"].append(bool(sc["sess"].whispering))
        sc.setdefault("line_heard", []).append(_seen_now)
        _file_ears(sc)
        # THE ERRAND'S DEED: the walker's own first spoken line teaches it.
        if speaker["cid"] == (sc.get("tell_from") or speaker["cid"]):
            _teach_tell_deed(conn, sc, speaker,
                             [w for w in members(sc) if w["cid"] != speaker["cid"]],
                             line, _seen_now, bool(sc["sess"].whispering),
                             player_id, now_min)
        # HIS EARS HEARD A VOICE (doors WP4, identity by voice). The line's
        # own name scan ran inside resolve_turn with the pair alone for
        # listeners; the lord standing here heard it spoken too — unless it
        # was said low. A voice he knows is a soul he knows, dark or no.
        if _seen_now and not sc["sess"].whispering:
            try:
                from db import name_knowledge as _nk_v
                _nk_v.notify_line_heard(conn, speaker["cid"], line,
                                        [player_id])
            except Exception as exc:
                print(f"[scene] voice hook skipped: {exc}")
        _tells = list(dict.fromkeys([d for d in (turn.get("tells") or ()) if d] + [
            _ta["deed_id"] for _ta in (turn.get("actions") or ())
            if isinstance(_ta, dict) and _ta.get("verb") == "tell" and _ta.get("deed_id") and _ta.get("ok", True)]))
        if _tells:
            _teach_tell_deed(conn, sc, speaker, [w for w in members(sc) if w["cid"] != speaker["cid"]],
                             line, _seen_now, bool(sc["sess"].whispering), player_id, now_min, deed_ids=_tells)
        try:
            from db.idle_engine import _log_lane, scene_acts_words
            # bf1107b P5 (user 11-07: "do they actually do actions?"): the
            # deeds the line carried ride the row; its room is resolved there.
            _log_lane("scene", speaker["cid"], speaker["name"],
                      f"“{line}”", now_min,
                      target=other["name"], applied="scene:line",
                      acts=scene_acts_words(
                          turn, {w["cid"]: w["name"] for w in members(sc)}),
                      conn=conn)
        except Exception:
            pass
        # If the lord is standing here, he HEARS it: a bubble over the
        # speaker's head, carried by the next pulse. The talk goes straight on
        # either way - there is no gate on his clock (see "THERE IS NO GATE").
        _hear(conn, sc, _seen_now, player_id)
    elif not _spoke:
        # A WORDLESS TURN IS STILL A TURN. The soul chose to say nothing (a
        # `follow` act and a beat of walking, a silence held) and until now the
        # beat vanished from the ear's transcript - so the other soul seemed to
        # speak twice running. It is filed as a stage direction: it shows in
        # the monitor, counts toward no reckoning (`real_lines` is SPEECH) and
        # is never voiced as a bubble (`_hear` skips a stage direction).
        _beat = _beat_line(turn)
        if _beat:
            _file_stage_line(sc, speaker["cid"], _beat,
                             bool(sc["sess"].whispering), _seen_now)
            try:
                from db.idle_engine import _log_lane, scene_acts_words
                _log_lane("scene", speaker["cid"], speaker["name"], _beat,
                          now_min, target=other["name"],
                          applied="scene:beat",       # bf1107b P5: + its deeds
                          acts=scene_acts_words(
                              turn, {w["cid"]: w["name"] for w in members(sc)}),
                          conn=conn)
            except Exception:
                pass

    # bf1107c C1 (user 11-07: "NPCs SHOULD be able to move coin"): coin a soul
    # hands over in a scene (a 'give', a paid bribe) used to leave no line, for
    # only the speech was kept. A fixed narration beat is allowed; it is filed
    # as a stage direction so the room and the idle panel SEE the hand-over.
    try:
        from db.finance_model import fmt_lsd as _lsd_c1
        _coin_lines = []
        _names_c1 = {w["cid"]: w["name"] for w in members(sc)}
        for _a in (turn.get("actions") or ()):
            if (isinstance(_a, dict) and _a.get("kind") == "gold"
                    and _a.get("ok") and int(_a.get("value") or 0) > 0):
                _tn = _names_c1.get(_a.get("target_id")) or _a.get("target") \
                    or "them"
                _coin_lines.append(
                    f"*{speaker['name']} hands {_tn} "
                    f"{_lsd_c1(_a.get('value'))}.*")
        for _d in (turn.get("deeds") or ()):
            if isinstance(_d, dict) and _d.get("coin") and _d.get("text"):
                _coin_lines.append(str(_d["text"]))
        for _cl in _coin_lines:
            _file_stage_line(sc, speaker["cid"], _cl,
                             bool(sc["sess"].whispering), _seen_now)
            try:
                from db.idle_engine import _log_lane
                _log_lane("scene", speaker["cid"], speaker["name"], _cl,
                          now_min, target=other["name"],
                          applied="scene:beat", conn=conn)
            except Exception:
                pass
    except Exception as exc:
        print(f"[scene] coin line skipped: {exc}")

    if _warned:
        close("they set out to warn")
        return "scene:closed"
    if turn.get("invited"):
        # W4.1: asked in before a farewell is read, so "come, sit with her -
        # I must go" leaves the newcomer in the talk the speaker walks out of.
        try:
            _seat_invited(conn, sc, turn["invited"], locations, player_id,
                          now_min)
        except Exception as exc:
            print(f"[scene] invite skipped: {exc}")
    _mo_f = sc.get("moment")
    if (_mo_f and _mo_f.get("stage") == "seeker" and speaker["cid"] == _mo_f.get("seeker")
            and turn.get("end_parley_requested") and not turn.get("leave_room")
            and _intimacy_offer(sc, _mo_f)[1] is not None):
        # user 11-08: the seeker's last line offered AND said farewell ("close the talk" is in
        # its cue): the talk stays open for the other's answering line, then closes.
        return "scene:line"
    if turn.get("leave_room") or turn.get("end_parley_requested"):
        if turn.get("leave_room") and (_go_lv := _proposal_of(turn)) and _go_lv.get("to") and _go_lv["to"] != sc.get("room"):
            try:
                from db import idle_engine as _ie_gl, order_engine as _oe_gl
                _gnm = _go_lv.get("name") or _place_name(conn, _go_lv["to"])
                _oe_gl.set_self_order(conn, speaker["cid"], _go_lv["to"], _gnm, GO_ARRIVAL_HOLD_MIN, now_min, why=f"went to {_gnm}", origin="spoke", live_self_orders=0)
                _ie_gl.depart_after_parley(conn, speaker["cid"], now_min, locations=locations, dest=_go_lv["to"])
            except Exception: pass
        if _depart(conn, sc, speaker["cid"], "they took their leave"):
            return "scene:left"
        if turn.get("leave_room"):
            close("they parted")
        else:
            close("they took their leave")
        return "scene:closed"
    # THE WALK: a proposal recorded, answered, or begun (module docstring).
    _walk_verdict = _judge_walk(conn, fort_id, sc, speaker, turn, locations,
                                player_id, now_min)
    if _walk_verdict:
        return _walk_verdict
    return "scene:line"


def advance(conn, fort_id, locations, roster, player_id, events_out, ai_client,
            now_min):
    """One line of the conversation, if one is due. Returns a short verdict string.

    THE SYNCHRONOUS DRIVER: prepare, call and commit in one go on the caller's
    thread - what every caller but the idle pump's pipeline gets (the probes, a
    pump with no voice to call). A turn both
    GENERATES and WRITES, and it costs the calling thread a few seconds when a
    line lands. The pump itself uses advance_prepare / advance_commit instead.

    A line already in flight on the pipeline means this one would be a second,
    racing line of the same talk: it answers "scene:busy" and does nothing - the
    pulse will commit the one in flight.
    """
    if _job is not None:
        return "scene:busy"
    gen = _advance_gen(conn, fort_id, locations, roster, player_id, events_out,
                       ai_client, now_min, split=False)
    try:
        next(gen)
    except StopIteration as done:
        return done.value
    gen.close()
    raise RuntimeError("npc_scene.advance: the synchronous driver was asked to wait")


# THE PIPELINE'S HALF OF A SCENE LINE (the conductor, 2026-10-06) ---------------
#
# prepare -> [background thread: the model call] -> commit, a pulse apart, with
# one job at a time. The job holds the suspended generator, so every local the
# commit half needs (speaker, scene, the cast, the turn's own state) is still
# there when the model answers.
_job = None         # the SceneJob in flight, or None - at most one, ever


class SceneJob:
    """One scene line on the pipeline. `run` is the ONLY thing a background
    thread does with it: the model request. Everything else is the request
    thread's, before (advance_prepare) and after (advance_commit)."""

    kind = "scene"

    def __init__(self, sc, gen, req, clock):
        self.sc = sc
        self.gen = gen
        self.req = req
        self.clock = clock
        self.plan = None
        # bf1107b P3: this job is the pair's end-of-scene consent (db/scene_consent),
        # not a spoken line - close() must know to fall back rather than lose it.
        self.consent = bool(getattr(req, "consent", False))
        self.speaker_cid = None
        try:
            self.speaker_cid = (req.args[1] or {}).get("id")
        except Exception:
            pass
        self.started = False      # handed to a thread
        self.t_queued = None      # monotonic, when it was handed over
        self.done = False         # the thread has finished (result or error)
        self.result = None
        self.error = None
        self.t_start = None
        self.t_done = None
        self.on_done = None       # the pump frees the single-flight slot here

    def run(self, _evs=None):
        self.t_start = time.monotonic()
        _TURN_TLS.in_scene_gen = True
        try:
            self.result = self.req.call(self.plan)
        except BaseException as exc:   # surfaced to the commit, never lost
            self.error = exc
        finally:
            _TURN_TLS.in_scene_gen = False
            self.t_done = time.monotonic()
            self.done = True
            cb = self.on_done
            if cb:
                try:
                    cb(self)
                except Exception:
                    pass

    def seconds(self):
        if self.t_start is None or self.t_done is None:
            return None
        return self.t_done - self.t_start


def pending_job():
    """The scene line on the pipeline, if there is one."""
    return _job


def drop_job(reason="dropped"):
    """Abandon the line on the pipeline without applying it: its suspended turn
    is closed, nothing it was waiting to write is written. The model call, if it
    is still running, finishes into a job nobody reads."""
    global _job
    job, _job = _job, None
    if job is None:
        return None
    try:
        job.gen.close()
    except Exception:
        pass
    print(f"[scene] the line in flight was discarded - {reason}")
    return job


def drop_job_for(cid):
    """A soul has gone (died, exiled): the line she was speaking never lands."""
    job = _job
    if job is not None and cid in member_cids(job.sc):
        drop_job(f"{cid} is gone")


def advance_prepare(conn, fort_id, locations, roster, player_id, events_out,
                    ai_client, now_min):
    """THE PREPARE HALF of one scene line, on the request thread.

    Returns (verdict, job). A scene that needs no model this turn - it ended
    (parted, timed out, spent, the lord joined), spoke its staged opening,
    stepped its walk, or must yield to the lord's own turn - returns
    (verdict, None) and the pump has used its floor. A scene that wants a line
    returns (None, job): the prompt is already built (every database read done),
    and the pump hands `job.run` to the background slot.

    Raises exactly what `advance` would raise - the pump closes the scene on it,
    as it always has. A line already in flight is "scene:busy".
    """
    global _job
    if _job is not None:
        return "scene:busy", None
    clock = {"now_min": None}
    gen = _advance_gen(conn, fort_id, locations, roster, player_id, events_out,
                       ai_client, now_min, split=True, clock=clock)
    try:
        req = next(gen)
    except StopIteration as done:
        return done.value, None
    except BaseException:
        gen.close()
        raise
    sc = _scene
    job = SceneJob(sc, gen, req, clock)
    try:
        job.plan = req.build()            # the prompt's database reads
    except BaseException:
        gen.close()
        raise
    _job = job
    return None, job


def _stale_reason(job, locations, roster):
    """Why the world no longer wants this line, or None. Asked at commit: the
    line was built a pulse ago, and a pulse is long enough for the lord to join
    the talk, for one of them to walk out, or for one of them to die."""
    sc = job.sc
    if _scene is not sc:
        return "the talk closed under it"
    cast = members(sc)
    m = _main()
    pm = set(getattr(m, "active_parley_members", None) or []) if m else set()
    if pm & {w["cid"] for w in cast}:
        return "the lord drew one of them into his parley"
    _rms = {locations.get(w["cid"]) for w in cast}
    if sc.get("threshold") and _rms <= set(sc["threshold"]):
        _rms = set()   # bf1107b P4: either side of the doorway is together
    if not sc.get("walk") and len(_rms) > 1:
        return "they no longer stand together"
    if roster:
        on_roster = {r.get("cid") for r in roster}
        gone = [w["name"] for w in cast if w["cid"] not in on_roster]
        if gone:
            return f"{', '.join(gone)} is no longer on the keep's roster"
    return None


def advance_commit(job, locations, roster, now_min):
    """THE COMMIT HALF, on the request thread, once `job.done`: resume the turn
    with what the model said and let it finish - parse, feelings, deeds, history,
    memories, then the scene's own bookkeeping. Returns the verdict `advance`
    would have returned.

    A line the world has moved on from is DISCARDED, never applied: nothing is
    written, the next prepare closes the talk if it is really over, and the log
    says why. The model's error, if it had one, is thrown into the suspended
    turn where the old inline call would have raised it.
    """
    global _job
    if _job is job:
        _job = None
    why = _stale_reason(job, locations, roster)
    if why:
        try:
            job.gen.close()
        except Exception:
            pass
        who = (job.sc["a"]["name"], job.sc["b"]["name"])
        print(f"[scene] {who[0]} and {who[1]}: a line came back stale - {why} "
              f"- discarded")
        return "scene:stale"
    job.clock["now_min"] = now_min
    try:
        if job.error is not None:
            job.gen.throw(job.error)
        else:
            job.gen.send(job.result)
    except StopIteration as done:
        return done.value
    job.gen.close()
    raise RuntimeError("npc_scene.advance_commit: the turn asked for a second call")


# What the room's ear - and a bubble - shows of a line spoken LOW: the lord sees
# the lean-in, never the words. One text for both (room_exchange masks the same
# line the same way). The words live in db/when, beside the joiner's veil
# (when.veiled), so a transcript and a bubble never say it two ways.
from db.when import LOW_VEIL  # noqa: E402


def _hear(conn, sc, seen, player_id):
    """The line just filed (the last of `sc["lines"]`) reaches the lord's eyes
    as a speech bubble, if he was standing in the room for it (`seen`): queued
    here, carried by the next pulse (`pop_scene_talk`).

    NOT SPEECH, NO BUBBLE: a stage direction the scene FILED (a wordless turn's
    beat, the walk's narration) and a line that is nothing but `*narration*`
    hang over nobody's head - the narrator's caption would be put in a soul's
    mouth. A line spoken LOW is the veil in its speaker's bubble. Names are the
    LORD's labels (a stranger is a described figure), asked now, so a name
    voiced in his hearing is already the name. The last three are kept: a lazy
    pulse must not unload a backlog of stale bubbles.

    This is ALL hearing is. It sets no gate, spends no game minute and counts
    toward nothing - the talk goes on whether or not anyone is looking."""
    if not seen or not sc.get("lines"):
        return
    i = len(sc["lines"]) - 1
    if _stage_flags(sc, i + 1)[i]:
        return
    lows = sc.get("line_low") or []
    low = bool(lows[i]) if i < len(lows) else False
    text = LOW_VEIL if low else sc["lines"][i]
    if not low:
        try:
            from db import when as _when_h
            if _when_h.is_stage_direction(text):
                return
        except Exception:
            pass
    by = list(sc.get("line_by") or ())
    cid = by[i] if i < len(by) else (
        sc["a"]["cid"] if i % 2 == 0 else sc["b"]["cid"])
    who = next((w for w in members(sc) if w["cid"] == cid), sc["a"])
    _talk["lines"].append({
        "key": _exchange_key(sc),
        "cid": who["cid"], "name": _lord_name(conn, who, player_id),
        "text": text, "whisper": low, "t": time.monotonic()})
    del _talk["lines"][:-3]
    sc["talk_shown"] = True


def show_line(key, cid, name, text, low=False):
    """A line spoken somewhere the lord stands, queued as a speech bubble for
    the next pulse (`pop_scene_talk`) - for a talk that is NOT the keep's
    background scene: the council's own driver (db/council_absent), whose
    business an excused lord watching from the hall sees as bubbles (bug inbox
    10-21). The caller has already decided he was in the room for it. Bare
    narration hangs over nobody's head, exactly as `_hear` rules."""
    t = str(text or "").strip()
    if not t or not cid:
        return
    if not low:
        try:
            from db import when as _when_s
            if _when_s.is_stage_direction(t):
                return
        except Exception:
            pass
    _talk["lines"].append({
        "key": str(key or cid), "cid": cid, "name": name or "someone",
        "text": LOW_VEIL if low else t, "whisper": bool(low),
        "t": time.monotonic()})
    del _talk["lines"][:-3]


def pop_scene_talk(player_id=None, locations=None):
    """What the lord heard since the last pulse, for the pulse to carry to the
    client - which hangs each line over its speaker as a speech bubble. Drained
    on read.

    None when there is nothing. Otherwise {"key", "joinable", "lines", "over"?}:

      key       the exchange's own key, `<a cid>|<b cid>` - what the client
                groups the bubbles of one talk by
      joinable  whether a Join button belongs on these bubbles: the talk is
                still live and in his room, nobody is walking, and his own
                parley is NOT open (the door takes both souls into a parley of
                his own, and refuses him while one is). Read NOW, not when the
                line was spoken - what he can do is what he can do at this
                moment
      lines     [{cid, name, text, whisper}] in speaking order, at most three
                and none older than TALK_STALE_S, names the LORD's labels, a
                whispered line already the veil
      over      keys of exchanges he had been hearing that have closed since
                (present only then): the client takes their Join buttons away
    """
    now = time.monotonic()
    q = [e for e in _talk["lines"] if now - e["t"] <= TALK_STALE_S]
    over = list(_talk["over"])
    del _talk["lines"][:]
    del _talk["over"][:]
    if not q and not over:
        return None
    key = q[-1]["key"] if q else None
    lines = [{k: e[k] for k in ("cid", "name", "text", "whisper")}
             for e in q if e["key"] == key]
    sc = _scene
    joinable = bool(
        key and sc and key == _exchange_key(sc)
        and not sc.get("walk") and player_id and locations
        and locations.get(player_id) == sc.get("room")
        and not sc.get("threshold")   # bf1107b P4: no Join on a door talk
        and not _lord_in_parley())
    out = {"key": key, "joinable": joinable, "lines": lines}
    if over:
        out["over"] = over
    return out


def room_exchange(room_id, conn=None, player_id=None):
    """The live conversation in `room_id`, as the ear receives it — or None.

    THIS IS WHY IT LIVES HERE. The talk used to be published into drama's
    `_recent_chats`, the pipe `mechanical_chats` fills with canned colour
    ("Cold coming off the stones tonight"), because every consumer already knew
    how to read that shape. The cost was a live object pretending to be a cached
    record: the ambient tick had to be taught not to sweep it away, a cooldown
    written for replayed small talk had to be exempted for it, staleness checks
    in fort and minute had to be satisfied by something that is by definition
    neither stale nor remembered — and the client had to be TOLD to re-read a
    record the server was holding all along. A live scene is a live object; ask
    it. `_recent_chats` goes back to being what it was built for: canned colour
    and rumour.

    The shape is unchanged, because it is a good shape: `lines` is the whole
    exchange in speaking order and the consumer assigns speakers by ALTERNATION
    (a, b, a, b…), starting with the mover.

    `conn` + `player_id` mask the two names through the LORD's knowledge — a
    speaker he cannot name is a described figure, exactly as the feed shows him.
    Re-asked on every call, so a name voiced in his hearing upgrades the label
    mid-talk. Without them the true names come back (the door's ear withholds
    names on its own account: words through wood have no faces).
    """
    sc = _scene
    if getattr(_TURN_TLS, "in_scene_gen", False) or not sc or not room_id or room_id not in scene_rooms(sc) \
            or not sc.get("lines"):
        return None
    # A lowered voice is heard only by the two heads bent together — the lord
    # standing in the room sees the lean-in, never the words. The true line
    # stays in the transcript (the referee and the pair's own memories heard
    # it); only the room's copy is masked.
    shown = [(LOW_VEIL if low else ln)
             for ln, low in zip(sc["lines"],
                                sc["line_low"] or [False] * len(sc["lines"]))]
    # WHICH OF THEM HE ACTUALLY HEARD. The room's copy is replayed whole on
    # every refresh, so a talk that had been running before he opened the door
    # arrived as a wall of words he was never present for. The flags ride
    # alongside; the consumer decides what to show.
    heard = _heard_flags(sc, "line_heard", len(shown))
    a_name, b_name = sc["a"]["name"], sc["b"]["name"]
    if conn is not None and player_id:
        try:
            from db.idle_engine import _seeker_shown_name
            a_name = _seeker_shown_name(conn, sc["a"]["cid"], a_name, player_id)
            b_name = _seeker_shown_name(conn, sc["b"]["cid"], b_name, player_id)
        except Exception:
            pass
    # WHO SPOKE EACH LINE, said rather than implied. `lines` used to be
    # documented as "a, b, a, b… in speaking order" and the consumer counted
    # its way down — which silently mis-credits the whole tail of a transcript
    # the moment one turn produces no line. The alternating shape is preserved
    # for any old reader, but `by` is the truth.
    by = list(sc.get("line_by") or ())
    speakers = []
    for i in range(len(shown)):
        cid = by[i] if i < len(by) else (
            sc["a"]["cid"] if i % 2 == 0 else sc["b"]["cid"])
        speakers.append("a" if cid == sc["a"]["cid"] else "b")
    return {
        "room": sc["room"],
        "kind": "scene",
        "event_id": None,
        "a": {"cid": sc["a"]["cid"], "name": a_name},
        "b": {"cid": sc["b"]["cid"], "name": b_name},
        "lines": shown,               # in speaking order
        # 'a' or 'b' - never inferred. A JOINER's line (phase 4) is 'b' here:
        # the legacy reader knows two speakers. `by_cid` and `members` carry
        # the whole cast for any reader that does.
        "by": speakers,
        "by_cid": [(by[i] if i < len(by) else None) for i in range(len(shown))],
        "members": [{"cid": w["cid"], "name": w["name"]} for w in members(sc)],
        # per line: a stage direction the scene FILED (a wordless turn's beat,
        # the walk's narration) - no voice at a door, no speech bubble.
        "stage": _stage_flags(sc, len(shown)),
        "heard": heard,               # per line: was the lord in the room for it
    }
