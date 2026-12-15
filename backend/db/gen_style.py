"""Shared authentic-prose rules for every character-GENERATION prompt (world-gen
batch enrichment, the individual fallback, and on-demand commoner enrichment).


Ported from the dialogue prompt's period-register rule 2, anti-AI-tell rule 2b, and
the memory-writer ban (backend/main.py) so generated bios / secrets / memories read
as a real 1066 soul, not AI prose.

This is a CONSTANT: inject it into the STABLE system prompt, never the volatile
per-character user message, so the ~700-token system prefix keeps caching across
generation calls via llama's --slot-prompt-similarity.
"""

import random

# --- Shared building blocks -------------------------------------------------
# The dialogue prompt (main.py run_dialogue_generation rules 2/2b) composes
# from these SAME constants. Edit here, never inline there — the two copies
# had silently drifted apart before they were unified (2026-07-12).

# Union of both rule-sets' banned modern registers.
THERAPY_SPEAK_BAN = (
    "'process my feelings', 'set boundaries', 'it's a lot', 'toxic', "
    "'trauma', 'anxiety'"
)
ANACHRONISM_BAN = "no potatoes, tea, tobacco, clocks, gunpowder, 'okay'"

# The same ban, for a PAINTER (db/portrait.py). ANACHRONISM_BAN is written for
# prose and means nothing to a diffusion model — it has never heard of 'okay'.
# The painter runs at CFG 1, where a negative prompt is inert, so this must be
# able to ride the POSITIVE prompt.
IMAGE_BAN = ("no eyeglasses, no buttons, no zips, no wristwatch, no printed text, "
             "no watermark, no modern haircut, no cosmetics, no whitened teeth, "
             "no studio backdrop, no tattoos, no plastic, not a costume, "
             "not a re-enactor")

# The anti-machine-prose rule, minus context-specific examples (dialogue and
# generation keep their own BAD/GOOD pairs — spoken vs. descriptive prose).
AI_TELL_RULES = (
    "NEVER use the antithesis 'not X, but Y' / 'it is not X, it is Y' / "
    "'not merely X, but Y' / \"X isn't just Y\". NEVER reach for a metaphor "
    "or simile to sound literary -- especially predator-and-prey ('a wolf', "
    "'lambs to the slaughter', 'the wolves' den', 'circling like vultures'). "
    "Avoid 'a mix of X and Y', 'a symphony of', 'part of me...', neat "
    "rule-of-three flourishes, and portentous one-line endings. Say the "
    "plain thing plainly."
)

# --- Dress ------------------------------------------------------------------
# The enrichment profile never carried is_noble, a title, or wealth — so the
# model was told "attire reflecting their wealth" and never told the wealth. It
# guessed from the role string, and with kin (whose role is blank) it guessed
# PEASANT every time: 21-year-old noblewomen in stained kirtles, noble children
# in berry-stained rags. The profile now carries a 'station' (outfit_store.
# station_of), and this rule makes it binding. Portraits paint Character.clothing
# literally, so a lie here becomes a lie on the canvas.
# CLOTHES ARE VALUES (2026-09-28): a soul's dress is rolled from the
# 14th-century catalogue (db/outfit_values) and the prose derived from it
# (outfit_store.wear). The model no longer writes clothing at all: this
# rule keeps its old place in every numbered list and now says so.
DRESS_BY_STATION = (
    "clothing: say nothing of what they wear, not here and not in the physical description: their dress is decided elsewhere, from their station and means, and anything you wrote would contradict it."
)

AUTHENTIC_PROSE = (
    "AUTHENTIC PROSE -- applies to EVERY field you write (personality, physical, secret, memories, voice):\n"
    "- PERIOD REGISTER, England 1066: plain, older, concrete words. No modern idiom, slang, or "
    f"therapy-speak ({THERAPY_SPEAK_BAN}); no "
    f"anachronisms ({ANACHRONISM_BAN}).\n"
    f"- NO AI-WRITING TELLS. {AI_TELL_RULES}\n"
    # The BAD/GOOD pair that stood here was itself the bug it was trying to
    # prevent. A small model parrots any line it is shown, and the GOOD one was
    # a present-tense character SUMMARY -- "she has <feature> and rarely does
    # <habit>" -- so the shape it taught was the shape that came back: in a
    # played world nine of thirteen of the lord's recollections were sketches of
    # what a person is like rather than anything that happened, three of them
    # opening on the identical "<Name> has a way of ...". Describe the habit,
    # never write the line (see no-example-lines-in-prompts).
    "  Prefer the plain observable fact over the literary construction: what a "
    "watcher would actually notice, said once and left alone. Reach for no "
    "simile, no 'not X, but Y', no eyes that hold anything.\n"
    "- ORDINARY PEOPLE, NOT PROTAGONISTS. Most souls are unremarkable -- a plain worry, a small want, "
    "a dull routine. Do not make everyone bold, witty, tragic, or scheming; grounded and specific beats dramatic.\n"
    "- FIRST-PERSON MEMORIES: write them as this ordinary person would plainly remember it -- direct "
    "and concrete, no flourish.\n\n"
)

# --- Memories ----------------------------------------------------------------
# The counterpart to SECRET_PARTICULARS, and written for the same reason: the
# secret field got a whole constant with a clerk's checklist and came back
# concrete, while the memory rules stayed four lines at the bottom of each
# prompt and came back exactly as thin as the attention they were paid.
#
# Measured over the 173 long-term memories of a played world (wyndmerefell,
# 2026-08-14), every failure below is a COUNT, not an impression:
#   - 53/173 (31%) opened on one of FOUR verbs -- "I remember" (18), "I saw"
#     (17), "I watched" (10), "I stood" (8). One stance, four spellings.
#   - 46/173 (26%) carried a spectator verb and 35 OPENED on one. The old rule
#     demanded "a moment of CONSEQUENCE", so the model had the soul WATCH a
#     hinge: others quarrelling at table, a priest raising the Host, a decree
#     being signed. Watching a hinge satisfied the letter of the rule and left
#     the soul outside their own memory.
#   - 85/173 (49%) had no time marker AT ALL; of the 88 that did, 40 were "last
#     spring"/"last winter". SECRET_PARTICULARS calls a vague time a failure and
#     the memories were simply never held to it.
#   - the closing feeling-clause ("...and I felt a sharp irritation", "...making
#     me vow to see her ruin") and body-as-feeling ("my heart hammered against
#     my ribs" -- twice, on two unrelated souls).
#
# STRUCTURE ONLY, no content and no tone: the child prompts inject this too, and
# a child's memory must obey every line of it. Per no-example-lines-in-prompts
# there is not one sample memory here -- each rule describes the habit, because
# any line written out would come back verbatim on forty souls.
# THE THREE-BEAT FORM WAS THE TEMPLATE. Until 2026-09-05 this asked for
# deed, cost and verdict as three sentences in that order, and joined them;
# every soul's every memory then had the same three joints, and the player
# read the pattern within a handful of dossiers. The deed stays as its own
# one-sentence field (the field NAME is what killed the spectator openings,
# llm_util.compose_memory_beats); the rest is now one five-sentence
# perspective in whatever order the remembering brings it up, as the edge
# memories are written. The cost and the verdict survive as things the
# perspective must say somewhere, not as slots it must end on.
MEMORY_PARTICULARS_RETIRED_2026_09_05 = (
    "A MEMORY IS A VERY SHORT STORY, TOLD IN THREE SENTENCES:\n"
    "- THE DEED. The first words are the doing. Somebody acts on somebody: they "
    "take, refuse, lie, strike, confess, pay, promise, accuse, walk out. "
    "Somewhere AFTER the deed, say how old they were then -- offhand, the way a "
    "person says it while telling you what happened. Never open on an age, and "
    "never hang an age on a name as a label.\n"
    "- WHAT CAME OF IT. Say what it cost or changed: a debt, a dismissal, work "
    "lost, a door shut, a thing owed, a person no longer spoken to.\n"
    "- THE VERDICT. Close on what the one remembering makes of it now, in PLAIN "
    "SPEECH -- the word a person would really use. No image, no figure, nothing "
    "anybody is LIKE. The verdict judges what was DONE; it never announces what "
    "anyone learned, decided, understood, swore or vowed.\n"
    "- WRITE THE HANDS, THE OBJECT, THE ROOM -- what a watcher would actually "
    "notice, said once and left alone.\n"
    "- THE DEALT FACTS ARE CANON. Where the profile gives a memory its own "
    "'when', 'place', 'turns_on' or 'outcome_kind', that memory is built from "
    "exactly those. THE AGES GOVERN EVERYTHING: a memory from when they were "
    "eight is a child's memory and carries a child's business, not an adult's.\n"
    "- THE DEALT PHRASES ARE SUBJECTS, NOT WORDS. They name what the memory "
    "turns on. Write the thing itself, in the scene, in your own words -- never "
    "copy a dealt phrase into the memory.\n"
    "- Invent no kin, lords or places the profile does not give you.\n"
    "- EXACTLY THREE SENTENCES. Never a fourth.\n\n"
)

MEMORY_PARTICULARS = (
    "A MEMORY IS ONE THING THAT HAPPENED, WRITTEN TWICE:\n"
    "- THE DEED, one sentence. The first words are the doing. Somebody acts: "
    "they take, refuse, lie, strike, confess, pay, promise, accuse, walk out. "
    "It stands on its own, the way a person names the thing when asked what "
    "happened.\n"
    "- THE PERSPECTIVE, five sentences. The same happening as they tell it to "
    "themselves on a sleepless night. A history is made of a year, a place from "
    "the material given, a thing done, and what followed from it; the telling "
    "carries all four in whatever order the remembering brings them up, and "
    "somewhere in it says what it cost or changed and what they make of it now, "
    "in the plain word a person would really use. Its first sentence is the "
    "doing: who acted, what was said, what was wanted. The hands, the object "
    "and the room come in as the telling goes, each said once and left "
    "alone.\n"
    "- THE DEALT FACTS ARE CANON. Each memory in the profile's 'memories' list "
    "is built from exactly its own entry: 'when' is the year and the age, "
    "'place' is where, 'turns_on' is the thing the deed physically turns on, "
    "and 'eye' is the particular the remembering keeps coming back to, which "
    "surfaces once the scene is under way. THE AGES GOVERN EVERYTHING: a memory from when "
    "they were eight is a child's memory and carries a child's business, not "
    "an adult's.\n"
    "- THE DEALT PHRASES ARE SUBJECTS, NOT WORDS. They name what the memory "
    "turns on. Write the thing itself, in the scene, in your own words -- never "
    "copy a dealt phrase into the memory.\n"
    "- Invent no kin, lords or places the profile does not give you.\n\n"
)

# The rules above replaced a ban-list on 2026-08-31, after the shipped prompt
# produced "I watched Morag standing by the edge of the wood during the spring
# thaw ... as she stared at the path". Read that sentence against what the bans
# said: MEMORY_PARTICULARS forbade the opener "I watched" and "standing by while
# others quarrel"; EDGE_MEMORY_PARTICULARS forbade "watching the other at their
# work", "gaze lingering", and "a scenic spot to stand in and reminisce". Every
# content word in the failure was a word the prompt supplied while saying no.
#
# Negation does not suppress the activation of the noun that follows it; it just
# puts the noun in the context window. The bans were not merely failing, they
# were the source. Measured density of the old text was one
# never/no/failure/banned token every 13-19 words across 5,468 characters.
#
# So: say what to do. Where a ban named a concrete thing to avoid (scenic
# places, one kind of prop), the thing is DEALT per soul instead, where each
# call sees only its own and cannot collapse onto the shared example.
#
# ONE ban is kept, deliberately — "invent no kin, lords or places". A factual
# bound on hallucinating entities is respected as a negative, where a stylistic
# one is not.
# --- Edge memories ------------------------------------------------------------
# An edge memory is one soul's memory OF ANOTHER, and it is the memory the game
# leans on hardest: it is what a soul reaches for when that person walks in.
# Split out of the same 173 (107 edge / 60 personal), the edges are measurably
# the WORSE half -- the opposite of what the feature needs:
#   - 67/107 (62%) had NO time marker, against 33% of personal memories.
#   - 26/107 (24%) opened on a looking verb, and reading them, roughly half of
#     all edges are built on A GLANCE: eyes meeting across a room, being watched
#     while at work, a gaze lingering, being looked through. Two people looked
#     at each other and the model called it a relationship.
#   - the second template is the unanswered gift -- somebody brings the soul
#     herbs, bread, mint; the soul receives it; nothing follows.
#   - the third is the one the player noticed: standing somewhere picturesque
#     (a riverbank, a window, a stall, a hearth) while something is reminisced
#     over. 16% carry one of those settings.
#   - ~14 open on the associate's bare name, the same "<Name> has a way of..."
#     disease already recorded for the lord's recollections.
# Nothing passes between the two people in any of these, which is why they are
# interchangeable. The swap-the-name test below is the mechanical fix, and is to
# edge memories what "could a clerk enter it in a roll?" is to secrets.
EDGE_MEMORY_PARTICULARS = (
    "A MEMORY OF ANOTHER SOUL is held to a HARDER standard than a private one:\n"
    "- SOMETHING PASSED BETWEEN THEM. Words answered, coin paid or held back, "
    "work done or refused, a lie told to their face, a secret let slip, a blow, "
    "a favour asked and given or denied, a duty taken over, a name left off a "
    "list.\n"
    "- THE OTHER SOUL IS THE ONE WHO ACTS. The first sentence belongs to THEM: "
    "they are its subject and the deed is theirs. The one remembering may "
    "answer, refuse, pay or punish -- but that answer belongs in the SECOND "
    "sentence. A memory whose first sentence opens on 'I' is a memory about the "
    "wrong person.\n"
    "- BOTH OF THEM DO SOMETHING. One speaks or acts and the OTHER answers -- a "
    "word, a refusal, a payment, a turn of the back, a door shut. A gift or an "
    "order that meets no answer is half a memory.\n"
    "- ONE VOICE, NEVER TURNED. The one remembering is 'I', always. Never write "
    "'you', never address anybody, and never tell the memory from the other "
    "soul's side.\n"
    # The associate payload carries no gender at all today, so the model has
    # been guessing sex from Old English names -- which is why Eadwulf and
    # Beorhtric came back as men and Osgyth as a woman. Dealt pronoun plus the
    # third-party rule below: 0 slips in 96 memories on a cast chosen to mislead.
    "- THE PRONOUN IS DEALT, NOT GUESSED. Where a soul carries a 'pronoun', use "
    "exactly that word for them every time; their name tells you nothing about "
    "their sex. ANYONE ELSE is called by their trade or their place -- the "
    "bailiff, the miller's boy, the priest -- and never by a bare pronoun, so "
    "that every 'he' or 'she' can only mean the one soul.\n"
    "- THE TWO OF THEM CARRY IT. Others may be present, but the memory is never "
    "about what a third person did or suffered.\n"
    # The A/B that proved the rest of this constant also caught it collapsing
    # onto ONE template: an object passed from one person to the other, plus a
    # line of speech, over and over. Naming the failure is what stops it.
    "- WRITE TO THE DEALING YOU ARE DEALT. Where an associate carries a "
    "'what_passed' list, that is the business each memory of that person turns "
    "on — one entry per memory asked of you, in order: the first edge memory "
    "turns on the first entry, the second on the second. Where the subject of "
    "the memory is given to you in any other form, the same holds. It is not a "
    "suggestion and not a menu. Do not substitute another kind of dealing "
    "because it comes easier to write.\n"
    "- Two memories in which one person passes an object to the other and says "
    "a line are ONE memory written twice.\n"
    "- IT COULD ONLY BE THESE TWO. Build it out of what the profile actually "
    "gives you about this pair: their relation, their standing over one another, "
    "their trades, and the bond if one is named. THE TEST -- put a different "
    "name in the associate's place. If the memory still works, it is about "
    "nobody, and you must throw it out and write another.\n"
    # The ban that stood here named riverbanks, windows, stalls and doorways --
    # and riverbanks then turned up in 16% of edge memories. The place is DEALT
    # per pair now (MEMORY_PLACES), so each call sees one working location and
    # never the shared list of forbidden pretty ones.
    "- SET IT WHERE THEIR BUSINESS ACTUALLY HAPPENED -- the place the profile "
    "deals this memory, which is somewhere the two of them had reason to be.\n"
    "- Never open two edge memories of the same soul the same way.\n\n"
)

# --- What passed between two souls, DEALT per pair ----------------------------
# The same medicine as population_engine._MEMORY_KINDS, for the same disease one
# layer down, and the second thing the live A/B caught.
#
# Telling the model "something must pass between them" cured the empty
# glance-across-the-hall memory outright (nothing-passes fell 61% -> 7%, the
# glance 44% -> 0%). Then the model picked ONE way of complying and wrote it
# forty times: 18 of 40 edge memories had somebody HANDING somebody an object,
# and 14 of 40 closed on "and told me ...". Deleting the word "handed" from the
# rule moved nothing (18/40 again on the re-run) — the concept pulls it there,
# and a prompt cannot ask for a variety it does not deal. So the KIND of
# dealing is rolled per pair and spent in the prompt, and the model writes to
# the subject it is given instead of choosing its favourite.
#
# Deliberately NO "a gift given" entry — that is the template being broken up.
EDGE_DEALINGS = {
    "coin": "money between them — a debt, a price argued down, wages held back, "
            "a payment made late or short",
    "work": "work itself — a job done, botched, taken over, or refused; the "
            "thing one of them is FOR",
    "word": "words and nothing else — a promise, a warning, an insult, news "
            "carried, a name spoken for or against them",
    "permission": "a leave asked and given or withheld — a door, a gate, a "
                  "place at a table, a name on a list",
    "property": "a thing lent, broken, kept, returned or taken — NOT a gift",
    "fault": "a mistake found out: one of them was wrong and the other knew it",
    "kindness": "an unlooked-for help, either way, that cost the giver something",
    "injury": "a hurt to the body or the standing — a blow, a shove, a shaming "
              "in front of others",
    "confidence": "something told that should not have been, or kept quiet when "
                  "telling it would have paid",
    "duty": "an order given, and how it was met — obeyed, dodged, twisted, or "
            "thrown back",
    "absence": "a time one of them was NOT there — a failure to come, a place "
               "left empty, a promise not kept",
}

# A child's world holds no wages and no shamings at table. The same dealings,
# cut to what passes between children (the child prompts reframe them again in
# their own terms).
CHILD_DEALINGS = ("work", "word", "permission", "property", "fault",
                  "kindness", "absence")


def edge_dealings_of(a_id, b_id, count, child=False):
    """The business each of A's memories of B turns on.

    Stable per ORDERED pair, so A's memory of B and B's of A draw different
    dealings — two people remember different business with each other — and a
    regenerated world tells the same story.
    """
    keys = sorted(CHILD_DEALINGS if child else EDGE_DEALINGS)
    rng = random.Random(f"edgedeal:{a_id}|{b_id}")
    return [EDGE_DEALINGS[k] for k in rng.sample(keys, min(count, len(keys)))]


# --- The rest of what a memory is built from, DEALT ---------------------------
# Same medicine as EDGE_DEALINGS, and the tables below were derived by A/B
# against the live model over ~900 generated memories (2026-08-31). Two rules
# govern every entry and both were learned by measurement:
#
#   1. EVERY ENTRY IS A NOUN PHRASE. When these were first written as clauses
#      with a subject and a verb ("one of them was punished, fined, or put out
#      for it"), the model pasted them into the prose verbatim — 3 of 24. As
#      noun phrases: 0 of 24. A dealt string that can be read as a sentence
#      will be written as one.
#   2. THEY ARE DEALT WITHOUT REPLACEMENT per soul (deal_distinct below).
#      Drawing with replacement gave one soul "a private chamber" twice.
#
# The variety has to be DEALT and cannot be prompted: frequency_penalty acts
# only within one completion, so it does nothing about forty souls each written
# in a separate call. Dealing outcome and verdict took "settled" from 3-in-5 to
# 0-in-24 and "always" from 4-in-5 to 0-in-24; dealing the object took "silver"
# from 7-in-24 to 2-in-24.

MEMORY_OUTCOMES = {
    "coin": "money between them — a debt, a sum withheld, a price still remembered",
    "duty": "an office or a task in other hands afterward",
    "silence": "a thing never spoken of between them since",
    "penalty": "a punishment, a fine, or a place lost",
    "keeping": "a thing kept, lost, or never given back",
    "telling": "the matter known beyond the two of them",
    "habit": "a small thing done differently ever since",
    "standing": "a rise or a fall in the household",
    "debt": "a favour owed and never called in",
    "door": "a door shut to one of them afterward",
}

# For a memory OF ANOTHER SOUL: the verdict judges that person.
EDGE_VERDICTS = {
    "named": "their failing or their strength, said plainly in a short sentence",
    "unchanged": "whether they are the same now as they were then",
    "wrong": "your own misjudgement of them, then or since",
    "puzzled": "the part of them you still cannot make out",
    "credit": "grudging credit for something you dislike",
    "settled": "what you settled that day about trusting them",
    "others": "what people say of them, set against what you know",
    "cost": "what knowing this about them has cost you",
}

# For a soul's OWN memory there is nobody to judge but the deed. These are
# deliberately not the EDGE set turned inward: a verdict with nowhere to go but
# the self lands straight in the machine ending ("...and I vowed", "...and I
# knew then") that this file spent a year removing. Every entry here points at
# the DEED. Measured 0 resolution-tails in 16.
SELF_VERDICTS = {
    "plain": "what the deed was, said plainly and without excuse",
    "worth": "whether it was worth doing, in hindsight",
    "others": "what people took it to mean, against what was true",
    "again": "whether they would do the same now",
    "cost": "what it took from them",
    "small": "how little it mattered to anyone else",
    "unfinished": "the part of it that was never settled",
    "wrong": "the thing they had misjudged",
}

# Working places, not scenic ones. This table exists so the old ban ("never a
# scenic spot ... no riverbanks, no windows to look out of") can be deleted:
# naming the forbidden places in a shared prompt is what put riverbanks in 16%
# of memories. A dealt place each soul sees only its own of cannot do that.
MEMORY_PLACES = {
    "hall": "the great hall at meat",
    "yard": "the yard, among the work of the day",
    "chapel": "the chapel, before or after the office",
    "gate": "the gate, with people coming and going",
    "stable": "the stables and the horses",
    "kitchen": "the kitchen and the stores",
    "solar": "a private chamber, the two of them alone",
    "road": "the road out of the demesne",
    "field": "the fields at work",
    "market": "the market, among strangers",
    "sick": "a sickbed",
    "grave": "a graveside",
    "mill": "the mill or the granary",
    "smithy": "the smithy or the workshops",
}

# What the deed physically turns on. Without it the model reaches for the same
# props: 'silver' appeared in 7 of 24 memories before this was dealt.
# WHAT THE EYE KEEPS COMING BACK TO. The edge engine's _OBSERVABLES did for
# shared histories what this does for a soul's own: fourteen tellings given
# only the deed and the place found the same two handles; a dealt particular
# pulls a different scene out of each. Noun phrases, per the law above, and
# nothing another person does -- these memories have no other party in them.
MEMORY_EYES = {
    "hands": "their own hands, and what the hands were doing",
    "table": "what lay on the table or the bench",
    "light": "the light, and where it fell",
    "sound": "a sound that carried from the yard or the next room",
    "smell": "the smell of the place",
    "worn": "what they had on, and how it sat",
    "beast": "an animal that was there",
    "door": "the door, and whether it stood open",
    "cup": "what was eaten or drunk, or left",
    "ground": "the mud, the dust or the stone underfoot",
    "count": "a thing counted -- coin, loaves, days, heads",
    "grip": "the tool or the thing held, and its weight",
    "touch": "the cold or the heat of the thing touched",
    "breath": "their own breath, held or let go",
}

MEMORY_OBJECTS = {
    "beast": "a beast — a horse, a hound, an ox, a hive, a hawk",
    "tool": "a tool of somebody's trade, and the work it stands for",
    "cloth": "cloth or clothing — a cloak, a kirtle, a bolt, a shroud",
    "food": "food or drink, and who got it",
    "writ": "something written — a tally, a charter, a list, a letter",
    "arms": "a weapon or a piece of harness",
    "land": "ground itself — a boundary, a strip, a hedge, a right of way",
    "relic": "something holy — a relic, a cross, a candle, an offering",
    "timber": "building work — a roof, a door, a wall, a bridge",
    "key": "a key, a lock, a seal, a thing shut away",
    "physic": "medicine, a wound, a dressing, a fever",
    "fire": "fire or water — a hearth, a flood, a well, a burning",
}


def deal_distinct(table, seed, count):
    """`count` DISTINCT entries from a dealt table, stable for a given seed.

    Deliberately without replacement: drawing with it gave one soul the same
    chamber for two different memories, which is the sameness these tables
    exist to prevent.
    """
    rng = random.Random(seed)
    keys = rng.sample(sorted(table), min(count, len(table)))
    return [table[k] for k in keys]

# --- Bond histories (db/memory_gen.py) ---------------------------------------
# Measured on earth-6 (2026-09-02): a memory of a BONDED soul built from four
# dice (dealing x object x outcome x verdict) was a slot machine — "she hid a
# leather strap under her bedding ... it has made our marriage heavy", dealt
# against a wife whose stored regard was trust 81 and attraction 100. Nothing
# in the payload said so, and the verdict landed at random against the bars the
# player could see one inch above the quote. The dealt beats were the SOURCE of
# the story; they should have been decoration.
#
# So for every associate that carries a bond, the standing of the pair is
# written FIRST (how_we_stand: a habit, present tense, held to the stored
# regard words as its truth), and the one anecdote is the day that standing
# was earned — its subject DERIVED from the regard and the relation
# (turning_of below), never rolled blind. The old beat tables stay for souls
# with no bond.
#
# Same laws as the tables above: every dealt string is a NOUN PHRASE (a
# clause gets pasted); dealt without replacement; no example lines anywhere.
BOND_PARTICULARS = (
    "HOW WE STAND. Where an associate carries a 'bond' block, write for them a "
    "'how_we_stand' passage: two or three sentences, first person, PRESENT "
    "tense, about the HABIT of the two of them -- what they do together, what "
    "the other gives freely and what they keep back, what the one remembering "
    "has come to expect of them. The bond's 'together' is the SUBJECT of that "
    "habit, to be written in the scene in your own words: the hour, the work, "
    "the hands, what is said and left unsaid there. 'their_regard' names what "
    "they hold toward me and 'your_regard' what I hold toward them; each is "
    "the TRUTH of the pair, and each is SHOWN -- enacted in what passes "
    "between us and in what each keeps back, in your own words. The 'kinship' "
    "line is canon: it says who they are to one another and what blood or "
    "office they share, and the other party's station is what the profile "
    "says. Their small like is a pleasure THEY take for their own sake; where "
    "it appears, it is something the one remembering has watched them seek. "
    "Where a 'mutual' names a third soul, that soul may be spoken of by name. "
    "A standing is a habit and is told as one: the ordinary shape of their "
    "dealings, year on year. Let the passage begin where the standing itself "
    "begins -- with what the other does, or with what they keep back, or with "
    "what I have come to expect of them.\n"
    "THE MEMORY OF A BONDED SOUL IS THE DAY NAMED BY 'turning'. That day really "
    "happened to these two and to nobody else; it fits the standing you have "
    "just written, and is told to the EDGE MEMORY standard -- they act first, "
    "both of them do something, three sentences. Ages are as dealt. Where "
    "either of them was a child that day, it is a child's memory: what "
    "mattered to a child, told as a child would have set it down that night "
    "because it mattered.\n\n"
)

# The user's counter-proposal (2026-09-02, reading earth-7): the slot format
# above (habit / what they give / what they keep back / present tense) is
# what makes every standing read alike and vague -- "she gives me her trust
# in the matters of the house, but she keeps her heart from me" is the regard
# bands transcribed into the slots. The payload is no longer thin, so the
# variety can come from the facts and the SHAPE can be left to the model.
# This is the concept-only rule, selected by BOND_PROMPT_STYLE; the two are
# benched side by side on the same souls before either ships by default.
BOND_CONCEPT = (
    "THE STANDING OF A BONDED PAIR. Where an associate carries a 'bond', "
    "write 'how_we_stand': three or four sentences in which the one "
    "remembering says what this person is to them and how it has gone "
    "between the two of them, from the years behind them up to now. Tense "
    "follows the telling. Everything in the bond is true and is your "
    "material -- who they are to each other, how each holds the other, what "
    "the other is like, what they take pleasure in, who else stands between "
    "them, what they do together -- and every entry is a SUBJECT to write to "
    "in your own words. Be as particular as these two people are: say what "
    "could be said of nobody else, in the hands, the object, the room, the "
    "thing said and the thing left unsaid. Plain speech, no figure.\n"
    "THE MEMORY OF A BONDED SOUL IS THE DAY NAMED BY 'turning', one day out "
    "of that history that really happened to these two and to nobody else, "
    "told to the EDGE MEMORY standard -- they act first, both of them do "
    "something, three sentences. Ages are as dealt. Where either of them was "
    "a child that day, it is a child's memory: what mattered to a child, "
    "told as a child would have set it down that night because it "
    "mattered.\n\n"
)

# Shared by both styles: the babe in arms, and the associate with no day.
BOND_INFANT = (
    "Where a bond carries 'infant', the other party is a babe in arms: the "
    "standing is what the one remembering does for, and feels toward, a "
    "child too small to answer, and there is no day to remember -- for that "
    "associate return the target_character_id and the standing only.\n\n"
)

# Bench on earth-7's fourteen souls (2026-09-02): the concept rule LOST.
# Given the shape, the model transcribed the payload -- "He is my elder
# brother, born of the same X and Y. I give him all my trust. We spend our
# evenings in the kitchen and what comes out of it" -- while the slot rule
# produced scenes ("I let her drink what she needs if the world grows too
# loud for her"). Freedom collapsed to fact-restating, not to sameness. So
# the third rule keeps the slots (the pressure that pulls a scene out) and
# changes WHAT they ask for: observables, in the other's hands, with the
# 'together' demoted to the WHERE, so the passage can no longer open on
# "We <together>" and the regard can no longer be named.
BOND_SCENE = (
    "HOW WE STAND. Where an associate carries a 'bond', write for them a "
    "'how_we_stand' passage of three sentences, first person, in whatever "
    "tense the telling wants. The bond's 'together' is only WHERE the two of "
    "them are most often found. The FIRST sentence is the bond's 'opens_on': "
    "something the OTHER does there, as a rule. The SECOND is what passes "
    "between the two of them as a rule, and what does not. The THIRD is the "
    "bond's 'ends_on': a thing the one remembering holds about the other "
    "and has never said aloud. The regard words and the kinship line are the "
    "TRUTH of the pair and are SHOWN in those three things, in your own "
    "words; the words themselves stay off the page. Their small like is a "
    "pleasure the other seeks for their own sake, seen once. Where a "
    "'mutual' names a third soul, that soul may be spoken of by name.\n"
    "THE MEMORY OF A BONDED SOUL IS THE DAY NAMED BY 'turning'. That day "
    "really happened to these two and to nobody else; it fits the standing "
    "you have just written, and is told to the EDGE MEMORY standard -- they "
    "act first, both of them do something, three sentences. Ages are as "
    "dealt. Where either of them was a child that day, it is a child's "
    "memory: what mattered to a child, told as a child would have set it "
    "down that night because it mattered.\n\n"
)

# Second bench, slots vs scene, same souls: scene's third sentence carried
# the passage ("he is the only one in this keep who does not make me want
# to hide", "I know he will never respect a man who only counts grain"),
# and the infant standing came right. Two tics were left -- every opening
# "He sits...", every close "I know..." -- so the opening and the close are
# DEALT per pair below, the same medicine as every other table here.
#
# "slots" = BOND_PARTICULARS (habit / give / keep back, present tense);
# "concept" = BOND_CONCEPT (what they are to each other, shape left free)
#             -- LOST: it transcribed the payload;
# "scene" = BOND_SCENE (three observables, 'together' as the where) -- SHIPS.
BOND_PROMPT_STYLE = "scene"

# What the first sentence of a standing turns on: the other's habit there.
STANDING_OPENINGS = {
    "hands": "a habit of their hands with the thing in front of them",
    "said": "a thing they say there every time, or refuse to say",
    "arrive": "the way they come in, or the way they leave",
    "look": "where their eyes go, and where they never go",
    "give": "a small thing they hand over there, unasked",
    "silence": "the silence they keep there, and what fills it",
    "temper": "the one thing there that always sours or brightens them",
    "body": "how they hold themselves there when they think themselves unwatched",
}

# What the last sentence turns on: the thing never said aloud.
STANDING_CLOSINGS = {
    "unsaid": "a thing about them the one remembering has never said aloud",
    "unasked": "the one question the one remembering has never put to them",
    "expect": "what the one remembering expects of them the day it comes to it",
    "fear": "the thing about them the one remembering is afraid of finding true",
    "owe": "what each of them owes the other, unpaid and unmentioned",
    "change": "how they have changed toward the one remembering, and since when",
    "envy": "the one thing of theirs the one remembering would have for their own",
}


def bond_rule():
    return {"concept": BOND_CONCEPT, "scene": BOND_SCENE}.get(
        BOND_PROMPT_STYLE, BOND_PARTICULARS)


# What the two of them habitually do together. Dealt per ordered pair so that
# forty households do not all sit by one fire.
TOGETHER = {
    "hearth": "the evening hour by the fire",
    "ride": "the ride out, side by side",
    "chapel": "the chapel bench at the office",
    "table": "the table at meat",
    "accounts": "the accounts and the tallies",
    "stable": "the stables at first light",
    "nursery": "the nursery and the small children",
    "hunt": "the hunt and the hounds",
    "sewing": "the sewing room and the linen",
    "letters": "letters carried between them",
    "walk": "the walk to the village and back",
    "sick": "the sickbed, either side of it",
    "garden": "the herb garden and the hives",
    "wall": "the walls at dusk, watching the road",
    "board": "the game board after supper",
    "kitchen": "the kitchen and what comes out of it",
}

# The day a standing was earned, when the regard itself names it. Each axis
# carries TWO phrases because the regard is DIRECTED: the first is spent when
# the feeling is the associate's toward the one remembering ('their_regard'),
# the second when it is the rememberer's own ('your_regard'). The adversarial
# review caught the single-phrase version reading fear backwards. Priority on
# a tie: the order below (attraction, trust, fear, esteem, opinion).
_AXIS_TURNINGS = (
    ("attraction", 60, "the day their feeling for me first showed",
                       "the day the feeling was first known"),
    ("trust", -20, "the day they stopped trusting me",
                   "the day I stopped trusting them"),
    ("trust", 40, "the day they first trusted me with a thing that mattered",
                  "the day they proved I could trust them"),
    ("fear", 20, "the day they learned what I could do to them",
                 "the day I learned what they could do to me"),
    ("esteem", -15, "the day I fell short in front of them",
                    "the day they fell short in front of me"),
    ("esteem", 30, "the day I did the thing they still measure me by",
                   "the day they did the thing I measure them by"),
    ("opinion", -10, "the day it went cold between us",
                     "the day it went cold between us"),
    ("opinion", 40, "the day I stood by them when it cost me",
                    "the day they stood by me when it cost them"),
)

# When the regard is flat there is still a day: dealt, adult business.
ADULT_TURNINGS = {
    "promise": "a promise kept late",
    "vigil": "a night sat up together",
    "quarrel": "a quarrel over a small thing",
    "journey": "a journey made together",
    "secret": "a secret kept for the other",
    "debt": "a debt paid without being asked",
    "loss": "a burial stood through side by side",
    "work": "a hard day's work shared",
    "fever": "a fever nursed",
    "gift": "a gift made by hand",
    "letter": "a letter that came late",
    "feast": "a feast that went wrong",
}

# The diary standard: the kind of thing a child sets down because it mattered
# to the child. Spent only when BOTH were under thirteen on the dealt day --
# two children, peers.
CHILD_TURNINGS = {
    "bully": "a bully faced down for the other",
    "dead": "a dead thing found in the wood and run from",
    "tree": "a fall from a tree",
    "blame": "a punishment taken for the other",
    "den": "a secret place shown",
    "dark": "a night lost in the dark",
    "beast": "a beast befriended",
    "dare": "a dare taken",
    "lie": "a lie told for the other",
    "kitchen": "a thing stolen from the kitchen together",
    "ride": "a first ride",
    "chapel": "a fright in the chapel",
    "fever": "a fever watched through",
    "broken": "a thing broken and hidden",
    "name": "a name-calling that stuck",
    "gift": "a gift made by hand",
}

# A grown person and a child on the dealt day (a mother and her boy of eight,
# a steward and the lord's small daughter). The review caught the peer table
# dealing a mother "a dare taken". The rememberer may be either party; the
# prompt's dealt ages say which.
CARETAKER_TURNINGS = {
    "fever": "a fever sat through at the bedside",
    "pony": "a first pony led by the rein",
    "lost": "a child lost in the crowd and found",
    "lesson": "a first skill taught hand over hand, a knot or a stitch",
    "scold": "a scolding that was remembered",
    "sweet": "a sweet slipped from the high table",
    "story": "a story told at bedtime",
    "fall": "a fall caught in time",
    "rod": "a punishment given and regretted",
    "cover": "a fault covered from the other parent",
    "letters": "the first letters taught",
    "carry": "a child carried home asleep",
}

CHILD_AGE = 13      # under this, a child on the dealt day
GROWN_AGE = 16      # this or over, a grown person on the dealt day


def turning_kind(you_were, they_were):
    """'child' (two children), 'caretaker' (a grown person and a child),
    or 'adult'. Ages are those on the DEALT day, not today's."""
    ages = [a for a in (you_were, they_were) if a is not None]
    if len(ages) == 2 and all(a < CHILD_AGE for a in ages):
        return "child"
    if len(ages) == 2 and min(ages) < CHILD_AGE and max(ages) >= GROWN_AGE:
        return "caretaker"
    return "adult"


def turning_of(their_regard, your_regard, seed, kind="adult"):
    """The subject of a bonded pair's one anecdote.

    `their_regard` is the associate's stored feeling toward the one
    remembering; `your_regard` the reverse, or None where the graph holds no
    such edge. At the forge only NPC->player regard is written, so the
    player's memories are grounded in how his kin hold HIM -- which is what
    the slide's bars show above the quote. NEVER mirror one into the other:
    fear, reproach and attraction do not commute. Children's days are dealt
    from the diary table, a grown-and-child pair from the caretaker table; an
    adult pair's is named by the loudest qualifying axis in either direction,
    else dealt. Deterministic per ordered pair."""
    if kind == "child":
        return deal_distinct(CHILD_TURNINGS, f"childturn:{seed}", 1)[0]
    if kind == "caretaker":
        return deal_distinct(CARETAKER_TURNINGS, f"careturn:{seed}", 1)[0]
    best, loudest = None, 0
    for regard, slot in ((their_regard, 2), (your_regard, 3)):
        for row in _AXIS_TURNINGS:
            axis, bound = row[0], row[1]
            v = (regard or {}).get(axis)
            if v is None:
                continue
            hit = v <= bound if bound < 0 else v >= bound
            if hit and abs(v) > loudest:
                best, loudest = row[slot], abs(v)
    if best:
        return best
    return deal_distinct(ADULT_TURNINGS, f"adultturn:{seed}", 1)[0]

# --- The soul sheet (db/soul.py) --------------------------------------------
# The rules that make a reaction ladder usable instead of decorative. Injected
# into the STABLE system prompt of the soul-writing call, same as AUTHENTIC_PROSE.

# THE most important rule in this file, and the likeliest failure of the whole
# feature. Given a quotable line, a small model will parrot it verbatim in every
# scene, and a character with a catchphrase is a puppet, not a person.
BEHAVIOUR_NOT_LINES = (
    "REACTIONS ARE BEHAVIOUR, NEVER DIALOGUE. Write what this soul DOES -- with "
    "their hands, their eyes, their feet, their silence. NEVER write a line they "
    "say, never a quotable phrase, never a catchphrase, never a favourite oath or "
    "pet word. If you hand them a line, they will say it every time they are angry "
    "for the rest of their life, and they will stop being a person.\n"
    # Same reason the pairs elsewhere in this file are gone: a demonstration of
    # the right answer is still a quotable line, and this rule of all rules
    # cannot afford to hand one over.
    "Write the body and the object: where the hands go, what gets set down or "
    "picked up, whether they move toward the other person or away, what they do "
    "with the pause. A reaction that could be transcribed is wrong.\n"
)

# The counterweight to the LLM's pull toward tragedy. AUTHENTIC_PROSE already
# says "ordinary people, not protagonists"; the wound needs it restated, because
# a field literally called "wound" invites melodrama.
ORDINARY_WOUNDS = (
    "EVERYONE CARRIES A WOUND; MOST ARE SMALL. A burnt hand. A father who never "
    "looked up. A name said wrong for twenty years and never corrected. It SHAPED "
    "them -- it did not DETERMINE them, and it is not their whole story. Reach for "
    "the murdered kin and the burnt village only when the dice actually dealt them. "
    "A small, exact, unglamorous hurt is worth more than a tragedy.\n"
)

# Values are dice. The model's job is to voice them, never to choose them.
VALUES_ARE_CANON = (
    "THE VALUES ARE CANON AND ALREADY ROLLED. A TRAIT is a pole this soul EMBODIES; "
    "a VALUE is a pole they ADMIRE -- the measure they hold a person to. They are "
    "NOT the same, and where they disagree you have found the heart of this "
    "character: a Craven soul who honours Brave is a coward who worships courage, "
    "and he knows it. Where a value is marked FALLS SHORT, that gap is what the "
    "identity question asks, what the private face hides, and what he cannot "
    "forgive in himself. Do not invent, rename, or soften the values you are given, "
    "and do not simply restate them -- SHOW what living with them is like.\n"
)

# ADULT-ONLY. Ported from the dialogue prompt's anti-censorship directive (main.py
# ~2245). Without it the model self-censors: it softens an Adulterer's secret into a
# coy "touched her hand" near-miss instead of an actual affair. Do NOT inject this
# into child prompts (they carry the opposite "keep everything innocent" rule).
MATURE_CONTENT = (
    "MATURE CONTENT IS PERMITTED: this is an adult, historically grounded simulation -- do NOT censor, "
    "sanitize, soften, or euphemise. Sex, adultery, violence, murder, theft, cruelty and dark medieval "
    "politics are fully allowed where a soul's traits call for them. When a secret or memory turns on such "
    "a deed, state the ACTUAL thing plainly and in full -- who, what, when -- never a coy hint or a "
    "near-miss. An Adulterer had a real affair; a Murderer truly killed; a Thief actually stole. Vagueness "
    "is a failure.\n\n"
)

# ADULT-ONLY, and the counterweight to this model's ONE reflex on the secret
# field: it writes a mood instead of an event. "I have loved someone I may not
# have for years, and never once said so" is a feeling; it names nobody, dates
# nothing, and cannot be found out, so it is not a secret at all -- a secret is a
# FACT about the past that someone could discover. MATURE_CONTENT already grants
# permission to say the thing; this demands the PARTICULARS.
SECRET_PARTICULARS = (
    "A SECRET IS AN EVENT, NOT A FEELING. Write the specific thing that happened, "
    "as this soul would have to admit it if caught -- and answer, in the secret "
    "itself, the questions anyone would ask next:\n"
    "- an affair: WHO with (name them, or say plainly what they are -- the "
    "miller's wife, a carter who comes through in spring), WHEN it began, HOW "
    "LONG it went on, whether it is still going.\n"
    "- a killing: WHO died, HOW they were killed, WHY, WHEN, and what was told "
    "afterward instead of the truth.\n"
    "- a theft or fraud: WHAT was taken, from WHOM, WHEN, HOW MUCH, how often, "
    "and where it is now.\n"
    "- anything else: the same standard -- a date or a season, a place, an "
    "amount, a person, a reason.\n"
    "Round numbers and vague times are a failure: 'three winters ago', 'eleven "
    "shillings', 'the summer the mill burned' -- not 'some years ago' or 'a "
    "sum'. Do NOT invent kin, lords or places the profile does not give you; a "
    "stranger, a trade, or a role is always safe.\n"
    # The two BAD/GOOD pairs here named a person (a reeve's wife), a trade (a
    # horse-trader), a sum and a cause of death, and a parroting model hands the
    # same reeve's wife and the same horse-trader to soul after soul. The
    # standard is stated as a CHECKLIST instead, which is what the pairs were
    # demonstrating anyway.
    "Test what you wrote: could a clerk enter it in a roll? It must survive "
    "naming WHO it happened with (a stranger, a trade, a role -- never invented "
    "kin), WHEN it began and whether it has ended, WHERE, and HOW MUCH or HOW "
    "MANY. A secret that answers none of those is a confession of a feeling, "
    "and a feeling is not a secret.\n\n"
)


# RULE 5c, ONE COPY FOR BOTH DOORS (drama arcs, 2026-10-20): the forge's
# ADULT_FIELD_RULES and the in-play door (main._adult_field_rules) both send it,
# so a soul enriched later tells its recorded secret deed exactly as one forged.
SECRET_DEED_RULE = "5c. secret_deed: when the profile carries one, the secret IS that deed. It truly happened; tell it as this soul holds it, first person, with the particulars rule 5 asks for. `kind` names it: an affair (it began in `year` and ended in `ended`), a one_night (once, in `year`), a theft, an embezzlement, a poison or a murder (in `year`). `with` is who it was with; `married` says who was married to another at the time, you, them or both, and that is what made it adultery. `victim` is who it was done to; where `is_your` is given, that is what the victim is to you, and the kinship is named by that word. `recorded_as` is what the world believes the death was; the secret is the truth beneath it. The year is the profile's, and nobody else is named in it.\n"


# 8b/8c (bug inbox 10-29): a lord's sister came out of this prompt as the
# keeper of the household accounts - personality, goals, secret and
# "never would" all hung on ledgers she had no post over - and she then
# spoke of "her" accounts in play. The sheet never saw the skills either.
# ONE text for both doors: population_engine.ADULT_FIELD_RULES and
# main._adult_field_rules each send it.
WORK_AND_SKILLS_RULES = (
    "8b. THEIR WORK: the profile's 'role', with its 'service' and 'title' where given, is the whole of the post this soul holds. Give them no office, trade, duty or charge beyond it, and write no personality, goal, secret or memory that has them already doing work that is not theirs. Wanting such work is another matter: one goal may be to win a post or to be trusted with a charge -- a hope they hold, never a duty they already do.\n"
    "8c. skills: the profile's 'skills' rate how able this soul truly is, from hopeless to master, at diplomacy (speech, persuasion, peacemaking), martial (arms and command), stewardship (money, stores, land and reckoning), intrigue (secrets, plots, reading others) and learning (letters, lore, healing). They are a fact about ABILITY, not a rule about what this soul cares for: draw on them where they colour the person, or leave them be. A soul may be fixed on a craft they are hopeless at, or careless of a gift they have. Only never write them as able where the skill says they are poor.\n"
)
