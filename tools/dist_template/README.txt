PROJECT SOVEREIGN
=================
England, 1066, more or less. You are a lord (or a lady) with a castle, a
family, a council and a county full of people who all have their own lives.
Every one of them remembers what you say to them, has opinions about what you
do, gossips about it, falls in love, schemes, gets ill, grows old and dies.
There is no story written for you. What happens is what you and they make of
it.

This is an early test version. Plenty works, some things are rough, and a few
are not built yet. There is a section near the end on what to expect. If
something looks wrong, press F8 and tell us (see "Reporting a bug").


CONTENTS
--------
  1. Getting it running
  2. Your first game
  3. Getting around
  4. Talking to people
  5. How time passes
  6. How the world works
  7. Your first few days: what to try
  8. Things people trip over
  9. What is rough or not built yet
 10. Keys at a glance
 11. Saving, quitting, and reporting a bug
 12. System requirements and settings
 13. Optional: the 31B model & custom GGUFs
 14. Source-available licence & forks


=====================================================================
1. GETTING IT RUNNING
=====================================================================
1. If the game came as a .zip, extract it ONCE to a folder on the computer's
   own drive (right-click -> Extract All, or 7-Zip, which is quicker). Play
   from that folder, not from inside the zip and not straight off a USB stick.

2. Double-click "Play Sovereign.bat". A console window starts the game's
   engine and then the game opens in its own window.

3. First launch — pick your AI model:
   The people in the game are written by an AI model. On first launch (if your
   copy did not come with AI weights pre-bundled), the start screen points you
   to Settings -> Model to download a local Gemma 4 model in 1 click directly
   from Hugging Face (pause/resume supported):
     - Fast (E4B, ~4 GB)   — fits 8 GB cards comfortably, fastest replies.
     - Full (26B, ~14 GB)  — best everyday writing for 12–24 GB cards.
     - Ultra (31B, ~16 GB) — for 32 GB-class cards (RTX 5090 / RTX 6000 Ada).
   Once downloaded, press Use and the model loads automatically (this takes a
   minute or two). If your PC is not up to local AI, you can choose Claude or
   NanoGPT on the same screen with your own API key (see section 12).

4. To stop, use Quit from the game's pause menu (Esc). See section 11 for why
   that matters.


=====================================================================
2. YOUR FIRST GAME
=====================================================================
On the start screen, choose TUTORIAL WORLDS. These are two ready-made realms,
already built and with faces already painted, so you can start straight away.
Each time you press Begin you get a fresh copy, so you can't spoil them.

  TUTORIA - the gentle start.
    You are Begin, a Count of twenty with one county, sworn to a duke. You are
    unmarried, and your mother, father, brother and sister live with you in
    the castle at Firstina. A quiet, Catholic corner of the world with modest
    money. Good for learning your household, finding a wife, and running one
    small county.

  TUTRIX - the deep end.
    You are Prima, a widowed Queen of thirty-four, ruling a whole kingdom from
    Primerose with two small children and no one above you. You follow the old
    Norse gods, the realm is rich, the court is full of secrets, and every
    duchy around you worships something different. You also have a secret of
    your own. Vassals, an heir to raise, and a lot of people watching you.

  Start with Tutoria.

NEW GAME forges a world of your own. A book walks you through choosing the
realm, your faith, your rank, your family, your looks and your tastes. Then
the world is built, which takes several minutes.

  - You may choose your ruler's secrets. A secret you choose is kept wherever
    the realm allows, and the book tells you under it when it cannot be (for
    example, a secret shared with kin needs a grown relative you could be
    drawn to).
  - "Past loves" decides how you begin: leave it to fate, start with at least
    one lover, or start with none.

Either way, a new world opens with a short Chronicle: a few illustrated pages
about your realm and family. Click or press Space to move through it, or Esc
to skip.


=====================================================================
3. GETTING AROUND
=====================================================================
THE ONE THING TO KNOW: RIGHT-CLICK DOES THINGS.
  Right-click the floor and choose "Move here" to walk there. Right-click a
  person, a door, a bed, a chair or a chest to see what you can do with it.
  Left-click mostly selects, inspects or drags the camera. Indoors, a left
  click on the floor only stops you walking.

THE GESTURE WHEEL
  Middle-click a person, a piece of furniture or yourself for a ring of
  physical things to do: sit, kneel, pray, eat, drink, dress, bow and so on.

THE CAMERA
  W A S D or the arrow keys to pan, Q and E to turn, mouse wheel to zoom,
  Home to reset the view. Right-drag also turns the view.

INSIDE BUILDINGS
  Buildings have storeys. Page Up and Page Down move between floors, or use
  the floor buttons on the right edge of the screen. Number keys pick a floor
  directly, and 0 is the cellar.

TOWNS
  Hold Z to see the names of shops and halls over their roofs. "The town's
  places" (top left) lists every building and will walk you to the one you
  pick. Click a building once to see what it is, click again to go in.

MAPS: LOOKING IS NOT TRAVELLING (TAB MAP OVERLAY)
  Press Tab (or click "The Known World" top left) to open the Map Overlay
  without losing your room or conversation. Your footing, postures, and any
  open parley stay frozen underneath; press Tab again (or click "Return to..."
  or Find Me) to snap straight back with zero reload, provided you did not
  advance time or travel elsewhere.

  Backspace leaves a talk and steps you "up" a level: room -> town -> county
  -> world map. You can look at any place on the map and click down into it,
  but that only moves your eyes. You are still standing where you were. A
  distant place you are only looking at appears dim and empty, with a "Travel
  to..." button. On the world map, keys 1 to 7 switch the map between terrain,
  kingdoms, duchies, counties, economy, faith, and war.

TRAVELLING
  To actually go somewhere, plan a journey: use "Travel to..." or "Plan a
  journey" on a place, right-click your horse, or open your Satchel (I) and
  unfold the map. Pick how you go, who comes with you, guards, food for the
  road, and where you stop each night. On the road you can ride on, halt,
  talk with your companions as you ride, or skip ahead to your arrival.
  Things happen on the road: weather, traders, bandits, other travellers.

ESC AND BACKSPACE
  Esc closes whatever is open, and when nothing is open it pauses the game.
  Backspace leaves a conversation and steps you out a level.

Press F1 or ? (or click the ? button on the clock plaque, or Esc -> Guide &
Tutorial) at any time to open the Royal Codex: searchable Field Guide, Guided
Tour chapters, Controls, and common pitfalls.


=====================================================================
4. TALKING TO PEOPLE
=====================================================================
Right-click someone and choose to speak with them. The conversation opens in a
panel at the side of the screen, and the people in it get cards beside it.

WHAT YOU SAY
  Type it in the box at the bottom and press Enter. Say whatever you like, in
  your own words. They answer in theirs.

WHAT YOU DO
  Typing "I give her a coin" or "*kisses him*" does NOT make it happen. Words
  are just words. To actually DO something, use the row of tabs above the box:
  Action, Body, Emote, Offer, Attempt, Command and Asks. Picking one puts a
  small "chip" above the box. Press Send and it happens, with or without words
  alongside. If what you typed sounds like an order or an offer, the game will
  ask whether you meant to do it for real.

  Offer: gifts, coin, a hug, a dance, your arm, a kiss. They decide, in their
         own turn, whether to accept.
  Attempt: persuade, deceive, intimidate, bribe, haggle. These can fail.
  Command: orders, for people who have reason to obey you.
  Asks: things you can ask of this particular person (a haircut from the
        barber, to see a shopkeeper's wares, and so on).

OTHER THINGS WORTH KNOWING
  - Whisper (the Voice toggle) lets you speak so others in the room can't hear.
  - Outdoors, anyone within about twenty paces hears you. Indoors, the room
    does.
  - In a group, click a person's card to speak to them in particular.
  - You can fold the panel away without ending the talk.
  - Alt+C gives you an eye-level camera for the conversation.
  - People also talk to each other. If you see a speech bubble with a Join
    button, you can walk into their conversation.
  - Nobody is obliged to like you, agree with you, or say yes. Consent in this
    game is always the other person's own answer.


=====================================================================
5. HOW TIME PASSES
=====================================================================
The calendar does not run on its own while you sit and watch. Time moves when
you DO things: walking, talking, reading, waiting, sleeping, travelling.

But the castle around you does not freeze. People walk from room to room,
chat, knock at doors and go about their day while you stand still. Their
lives carry on; the clock moves when you do.

  Space .............. let one minute pass
  The hourglass ...... wait half an hour before your next appointment, an
                       hour, six hours, a day, a week, or longer
  A bed .............. right-click it and choose when to be woken

Waiting a day or more opens the Span book. You choose what to spend the time
on and what should wake you. You watch the days turn and read what happened
at the end. Letters and emergencies will wake you early.

Each midnight, the whole world outside moves on: harvests, weather, wars,
other people's marriages and plots, all decided whether you saw them or not.


=====================================================================
6. HOW THE WORLD WORKS
=====================================================================
PEOPLE
  Everyone has a personality, things they want, things they love and hate,
  old hurts, and sometimes a secret. Their traits are visible on their
  dossier; their secrets are not, until you find out. They remember what you
  said and did, and they judge you by their own values, not yours. A ruthless
  act might disgust a kind priest and impress a hard knight.

  You don't know strangers. Someone you have never met is "a miller" until
  you hear their name. You learn more about a person by spending real time
  with them. Their dossier (right-click -> Dossier, or C for your own) fills
  in as you get to know them.

NEWS TRAVELS AT THE SPEED OF PEOPLE
  There are no magic pop-ups telling you what happened across the realm. In
  your own castle, a servant walks up and tells you. From further away, news
  comes by letter, and letters ride on real couriers and take days. Gossip
  spreads from person to person.

YOUR HOUSEHOLD
  Your castle is staffed by real people with daily routines: cooks, maids,
  guards, a nursemaid if there are small children, and your own page or
  handmaid, who wakes you and runs your errands. "Call your page" on your
  portrait card (bottom left) brings them to you. F opens your house and
  family tree; T opens the court.

THE COUNCIL
  Your Chancellor, Marshal, Steward and Spymaster, with others of the
  household, meet in the council hall at 9 in the morning every Monday and
  Wednesday. Walk in and you chair it: put matters to them, hear them out,
  break their ties. If you don't come, they sit without you and send you
  their advice afterwards. N opens the council book.

MATTERS: "BEFORE YOU" (B)
  Everything waiting on your decision ends up here: petitions, advice from the
  council, court cases, prisoners, offers from other rulers, money trouble.
  Answer in person and it happens at once. Answer from afar and your answer
  goes by letter, and only takes effect when it arrives.

MONEY AND FOOD
  Money is silver pennies: 12 to a shilling, 20 shillings to a pound. Every
  penny sits in a real purse or chest somewhere. On the first of each month
  your steward collects rents and pays wages. Run out and wages go unpaid,
  and unpaid people grow sour and eventually leave. Food is real too, stored
  and eaten week by week, and the year's grain comes in every September. A
  bad summer means a hungry winter. G opens the Economy book.

BUILDING
  You can pay for works in your county: mills, granaries, harbours, walls,
  stables, barracks and more. They are paid in monthly instalments and need
  timber, stone and tools. Fall behind on payments and they stall.

TOWNS
  Towns have market days, feast days, summer fairs, inns, bathhouses and
  shops. Shopping happens inside the shop: walk in to the counter to buy,
  sell, or order something made to measure. Market stalls in the square sell
  everyday goods. Merchants travel between towns and stay a day or two. Each
  September towns choose a reeve or mayor, and you may be asked to confirm
  them. O opens the Towns book.

FAITH
  Every person, county and realm follows a faith, and some keep a different
  one in secret. Your chaplain holds services and feast days you can attend.
  Prayer and alms raise your piety. Faith decides who may marry whom, how
  many wives a man may take, and how a marriage can end.

LOVE, MARRIAGE AND CHILDREN
  People fall for each other on their own, and everyone has a type. Marriages
  are arranged as contracts with dowries, and the family you promise without
  asking may object. Affairs happen, and an affair with someone married is a
  secret that can be seen, gossiped about, or used against you. Pregnancy is
  not announced: a woman suspects at two months, knows at three, tells only
  those she trusts, and shows at five. Children grow up day by day. Nobody
  under 18 marries or takes a lover. Intimate scenes in this version always
  fade to black.

INTRIGUE (P)
  You can hatch plots: poison or ambush a rival, turn their council against
  them, blacken their name, or try to unseat a ruler. Recruiting helpers makes
  a plot stronger, and also more likely to leak. Others are plotting too.
  Your Spymaster can place agents and buy informers in other courts. Know a
  secret and you can blackmail with it, though being caught at it is a crime
  of its own.

JUSTICE (M)
  Crimes seen or reported come up at your moot, held in the great hall at 9
  every Friday. You judge the cases, set fines, or deal with prisoners. A
  noble may demand trial by combat.

WAR (X)
  Wars are declared over claims, raids, or broken oaths, usually after the
  council has been heard. Vassals are called, levies raised, and armies
  march. Ride out with your army and you lead the battle yourself. Under
  siege, the gates close and the post stops, and you can order a night
  sortie or try to slip out of the sally port.

DEATH AND WHAT COMES AFTER
  Everyone ages and everyone dies, you included. Most deaths come after days
  in a sickbed, so there is time to say goodbye. When you die, you carry on
  as your heir. If the heir is a child, a regent rules until they come of
  age.

FACES
  People you have met get a painted portrait. The painter shares your
  graphics card with the people's voices, so faces are painted in batches
  while you sleep, or when you press "Paint now" in Settings. Strangers show
  their initials until then.


=====================================================================
7. YOUR FIRST FEW DAYS: WHAT TO TRY
=====================================================================
This is a suggestion, not a script. Nothing is required.

DAY ONE
  - In Tutoria, the in-game Guided Opening Tour starts automatically after
    the Chronicle (five short chapters that highlight the real controls as you
    try them, followed by a collapsible First-Week Compass). In Tutrix or a
    forged world, you can begin the tour from the Welcome card or replay any
    chapter anytime via F1 / ? (the Royal Codex) or Esc -> Guide & Tutorial.
  - First-time guide cards also appear once per system (parley, council,
    economy, deeds, intrigue, towns, military, spans, route planner, letters,
    sneaking). Toggle or reset them in Settings -> General or the Codex.
  - Right-click the floor and walk around your own castle. Go upstairs and
    down. Find the great hall, the council hall, your solar and the chapel.
  - Talk to your family and household. Ask your mother how she is. Ask the
    steward how the county fares. Ask the cook what the castle is short of.
    People speak differently to someone they love, fear or resent.
  - Open B (Before You). Something is already waiting for you: every new world
    starts with a live problem in your county. It might be money missing from
    the chest, raiders on the border, a scandal in the hall, a tax demand
    from your liege, or two of your councillors at each other's throats.
    Decide what to do about it.
  - Try an Offer: give someone a coin, or offer a hand to shake. Notice that
    they decide.

THE FIRST WEEK
  - Go to the council on Monday or Wednesday at 9. Use the hourglass's
    "until half an hour before..." option to get there in time. Put your
    day-one problem to them and see how they split.
  - Sit the moot on Friday at 9 and judge whatever has come up.
  - Ride or walk into your town. Go into a shop. Look around the market. Stay
    at an inn. Have a drink and listen to the locals.
  - Sleep in your own bed and see who has a face in the morning.
  - Look at G (Economy) before the first of the month, and again after it.

WHAT TO LOOK OUT FOR
  - Servants coming to tell you things. That is how news reaches you.
  - People who go quiet, avoid you, or look for you. Something has changed.
  - Letters. Read them; some want an answer.
  - Your own needs bars on the portrait card (bottom left): hunger, energy,
    company and so on. Hover over one to see what helps. Go too long without
    food or sleep and you will faint.
  - In Tutrix: your children, your vassals, and who at court knows what about
    you.

THINGS WORTH TRYING ONCE YOU ARE COMFORTABLE
  - Court someone (Tutoria) or arrange a match for a sibling.
  - Play dice with someone in a tavern (right-click a drinker).
  - Write a letter at a writing desk and wait for the answer.
  - Plan a journey to another county and talk to your companions on the road.
  - Wait a week with the hourglass and read the Span chronicle afterwards.
  - Find out someone's secret.


=====================================================================
8. THINGS PEOPLE TRIP OVER
=====================================================================
  - "I can't walk." Indoors, RIGHT-click the floor and choose "Move here".
    Left-click only stops you.
  - "I typed that I hugged her and nothing happened." Use the Offer tab. Typed
    words never make anything happen by themselves.
  - "I went to another town but nobody is there." You only looked at it on the
    map. Use "Travel to..." to actually go, or press Tab / Return to snap back
    to your room.
  - "Time isn't moving." It moves when you act. Press Space, use the hourglass,
    or go to bed.
  - "I missed the council." It sat without you. Its advice is in B.
  - "A room is full of floating cloaks." The wooden figures are still being
    carved for the people there. Give it a minute or two.
  - "Esc doesn't leave the conversation." Esc closes panels and pauses. Use
    Backspace or Take Leave to leave a talk.
  - "Where is the in-game guide?" Press F1 or ? (or click ? on the clock
    plaque) for the Royal Codex, Guided Tour, and Controls.
  - "Someone said a strange or wrong thing." The people are written by an AI
    model and it makes mistakes, more so on the Fast model. Press F8 and tell
    us what they said.


=====================================================================
9. WHAT IS ROUGH OR NOT BUILT YET
=====================================================================
So you know what's a bug and what simply isn't there yet:

  - There is no sound or music yet.
  - Towns away from home are built the first time you visit, while you ride
    in. The first visit to a big city can pause for up to a minute.
  - At market stalls, haggling with a stallholder does nothing; haggle with
    the market warden instead. Stalls selling the same thing share one stock.
  - The Towns book (O) only shows your home county's towns.
  - Many county works now rise with real crews and show on the grounds or
    bailey, though not every finished work has its own walk-in interior yet.
  - Doors don't re-lock themselves behind key-holders yet.
  - Only you can seek an annulment or divorce; other couples never do. There
    is no same-sex marriage yet.
  - Battles have no personal commander duels yet.
  - Loading an older save replaces your current game with no undo. Save under
    a new name first.
  - Very long sessions without sleeping in the game can slow things down. Save
    and restart if it gets sluggish.
  - On AMD cards, new worlds have no painted faces (the two tutorial worlds
    already have theirs). With the Claude internet option, new faces aren't
    painted either; NanoGPT does paint them.
  - On 8 GB cards, replies are slow on the Full model. The Fast model is about
    three times quicker but makes more mistakes.
  - The internet models (Claude and NanoGPT) are new and less tested than the
    local ones. If people stop talking and say "I cannot find my words", open
    Settings -> Model and press Check key.


=====================================================================
10. KEYS AT A GLANCE
=====================================================================
  Right-click ......... walk, or see what you can do with someone or something
  Middle-click ........ the gesture wheel
  W A S D / arrows .... pan the camera        Q / E ...... turn it
  Mouse wheel ......... zoom                  Home ....... reset the view
  Tab ................. open or close the Map Overlay without leaving your place
  Backspace ........... leave the conversation / step out a level
  Esc ................. close what's open / pause menu
  Space ............... let a minute pass
  V ................... sneak, or stand tall again
  Z (hold, in town) ... show building names
  PgUp / PgDn ......... change floor (1-9 pick a floor, 0 the cellar)
  U ................... cycle walls: up, cutaway, or down
  1 - 7 (world map) ... terrain, kingdoms, duchies, counties, economy, faith, war
  Alt+C ............... conversation camera
  Enter ............... send what you've typed (Shift+Enter for a new line)

  C your dossier        F your house          T the court
  K people you know     B before you          N the council
  J journal             L deeds               P intrigue
  I satchel             G economy             O towns
  X military            R realms and rulers   M the moot
  H calendar            F1 / ? Royal Codex    F3 performance readout
  F8 report a bug


=====================================================================
11. SAVING, QUITTING, AND REPORTING A BUG
=====================================================================
SAVING
  Esc -> Save writes a named save you can go back to. The world also keeps
  itself as you play. Esc -> Load restores a save, which replaces where you
  are now, so save first if you want to keep it.

QUITTING
  Always quit with Esc -> Quit. Do NOT close the window with the X. The game
  needs a moment to tidy its save away as it shuts down, and closing the
  window skips that. If the game is stuck, run "Stop Sovereign.bat".

REPORTING A BUG
  Press F8 the moment something goes wrong.
  - It captures only the game window (you can uncheck "include screenshot" if
    you'd rather not attach one, or draw on it to highlight what broke).
  - "include recent dialogue prompts & chat text" is UNCHECKED by default —
    only tick it if you want to share recent conversation context.
  - API keys, your Windows username, and local folder paths are automatically
    scrubbed from the report.
  - Reports are saved locally in bugs\inbox\ inside the game folder. When an
    official release has a drop-box configured, F8 also uploads the scrubbed
    report anonymously to a private write-only inbox so the developer can read
    it (nobody else can see your report).
  - If you ever send logs manually, zip bugs\inbox\ and VERSION.txt — never
    send API_KEYS.json.


=====================================================================
12. SYSTEM REQUIREMENTS AND SETTINGS
=====================================================================
- Windows 10 or 11 (64-bit).
- Disk space: about 24 GB for the game plus 4–17 GB depending on which local
  AI model you download (roughly 28–41 GB total). No GPU? The separate API
  Edition needs about 7 GB.
- A graphics card with 8 GB of video memory or more, OR an internet
  connection and your own API key (see below).
- 16 GB of system memory (32 GB recommended).
  Tip: turning on XMP/EXPO in the BIOS (memory at its rated speed) noticeably
  speeds the game up on 8-12 GB cards, because part of the model runs from
  system memory.

NVIDIA: keep the driver up to date (the NVIDIA app or nvidia.com). An old
driver stops the AI model starting, and the game says so.

AMD (EXPERIMENTAL): open Settings -> Model -> Graphics card and choose "AMD or
other (Vulkan)", then set Performance mode to match your card's memory (Auto
only works on NVIDIA). Keep the AMD driver up to date. Painted portraits need
NVIDIA.

SETTINGS -> MODEL
  "On this computer":
    Local Models (Hugging Face): download Fast (E4B, ~4 GB), Full (26B,
    ~14 GB), or Ultra (31B, ~16 GB) in 1 click, with pause/resume.
    Performance mode picks itself on NVIDIA: Low 8 GB, Mid 12 GB, 16 GB,
    High 24 GB, Ultra 32 GB.
    Dialogue model:
      Full (26B) - the best writing. The default on 12 GB cards and up.
      Fast (E4B) - fits an 8 GB card whole, so about three times quicker
                   there, but makes more small mistakes. The default on Low.
    Advanced: Custom local model (.gguf) - lets you pick any .gguf file in
      backend\models\ or elsewhere on disk (experimental; see section 13).

  A weaker PC? Use an internet model instead. Choose Claude or NanoGPT, press
  "How do I get a key?" for the steps and links, paste your key, press Check
  key, then Use (the game restarts once).
    Claude:  paid from prepaid developer credit on platform.claude.com. A
             Claude Pro chat subscription does NOT cover this.
    NanoGPT: a top-up balance, or NanoGPT's subscription, which covers Gemma 4
             31B and DeepSeek and includes daily portraits.
    Dearer models (Claude Opus, Gemini Argon and others) are not in the lists:
    NanoGPT's Advanced box takes any model NanoGPT offers, by its name. They
    write beautifully but can cost many times more - keep an eye on the cost.
  Your key is kept in API_KEYS.json in the game folder. Keep it private.
  Settings -> Model shows roughly what the session has cost so far.

OTHER SETTINGS WORTH KNOWING
  General:  interface scale, painted portraits on or off, "Show dice rolls"
            (see the hidden chances behind what you try), and Debug mode
            (shows everyone's hidden traits and secrets - a spoiler, but
            handy if something seems wrong).
  Graphics: quality, brightness, day and night, shadows, weather, and "Click
            to continue" so speech bubbles wait for a click.


=====================================================================
13. OPTIONAL: THE 31B MODEL & CUSTOM GGUFS
=====================================================================
If you have a 32 GB-class graphics card (an RTX 5090 or RTX 6000 Ada, with at
least 24 GB free), you can download the larger 31B model in 1 click inside
Settings -> Model -> On this computer (Ultra, ~16 GB), then choose Performance
mode "Ultra". You can also drop gemma-4-31B-it-qat-UD-Q4_K_XL.gguf manually
into backend\models\ (see backend\models\PUT_THE_31B_MODEL_HERE.txt).

ADVANCED: CUSTOM LOCAL MODELS (.GGUF)
  Under Settings -> Model -> On this computer, expand "Advanced: Custom local
  model (.gguf)" to select any .gguf file in backend\models\ or enter a full
  path to one on disk. Note this is experimental: Sovereign is tuned for
  Gemma 4 with 24k context and structured JSON grammar, so other models or
  smaller quants may break dialogue formatting or need more VRAM.


=====================================================================
14. SOURCE-AVAILABLE LICENCE & FORKS
=====================================================================
Project Sovereign is free, source-available software licensed under the
PolyForm Noncommercial License 1.0.0 (see LICENSE in this folder): free to
play, read, mod, and fork for non-commercial use — not for resale. Playing,
streaming, and making YouTube/Twitch videos (including monetized channels)
is explicitly permitted.

Third-party software, AI models, fonts, and runtime attributions are listed
in THIRD_PARTY_LICENSES.txt. See TRADEMARK.md for rules on naming community
forks.

This is a solo passion project offered as-is. Non-commercial community forks,
mods, and peer help in GitHub Discussions are warmly welcomed!
