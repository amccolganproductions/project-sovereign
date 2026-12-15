/**
 * Royal Codex Field Guide, Contextual First-Time Guides, and Pitfalls.
 * Strictly grounded in shipped Project Sovereign mechanics and verified bindings.
 */
import type { CodexCategory, CodexEntry, ContextualGuide, PitfallItem, SpoilerGate, TutorialContextFlags } from './types';

export const CODEX_CATEGORIES: readonly CodexCategory[] = [
  { id: 'basics', title: 'Basics & Controls', icon: 'controls' },
  { id: 'people', title: 'People & Parley', icon: 'voice' },
  { id: 'household', title: 'Time & Household', icon: 'wait' },
  { id: 'ruling', title: 'Ruling & Coin', icon: 'coffers' },
  { id: 'law_secrets', title: 'Law & Secrets', icon: 'moot' },
  { id: 'world_pastimes', title: 'Towns, Road & Pastimes', icon: 'map' },
];

export const CODEX_ENTRIES: readonly CodexEntry[] = [
  {
    id: 'controls_and_camera', categoryId: 'basics', title: 'Moving, Camera & Storeys',
    summary: 'Right-click moves and acts; left-click halts or inspects; middle-click opens the Gesture Wheel.',
    keywords: ['walk', 'move', 'camera', 'floors', 'storeys', 'walls', 'cutaway', 'wheel', 'esc', 'quit'],
    sections: [
      { heading: 'Walking & Acting', body: [
        '[[Right-click]] does things: right-click the floor and choose Move here to walk, or right-click a person, door, bed, chair, desk, wardrobe, or book to see its options.',
        'Indoors, left-clicking the floor only stops you walking. [[Middle-click]] yourself, another soul, or a furnishing for the Gesture Wheel (sit, kneel, pray, eat, drink, dress, bow).',
      ] },
      { heading: 'Camera, Storeys & Quitting', body: [
        'Pan with [[W]] [[A]] [[S]] [[D]], arrows, or [[Left-drag]]; turn with [[Q]] / [[E]] or [[Right-drag]]; zoom with [[Wheel]]; reset with [[Home]].',
        'Change storeys with [[PgUp]] / [[PgDn]], the right-edge floor strip, or [[1]]–[[9]] ([[0]] for the cellar). Press [[U]] to cycle Walls Up, Cutaway, and Walls Down.',
        '[[Esc]] closes the top sheet or pauses (always quit via [[Esc]] → Quit so the save folds cleanly). Press [[F1]] or [[?]] for this Codex, and [[F8]] to report a bug.',
      ] },
    ],
  },
  {
    id: 'maps_and_travel', categoryId: 'basics', title: 'Map Overlay, Looking & Travel',
    summary: 'Glance at the atlas with Tab without losing your room, and plan real journeys when you mean to travel.',
    keywords: ['map', 'tab', 'overlay', 'travel', 'journey', 'road', 'route', 'modes', 'atlas', 'find me'],
    sections: [
      { heading: 'Non-Destructive Map Overlay', body: [
        'Press [[Tab]] or click The Known World (top-left breadcrumb) to view the atlas over your live room or street — your exact footing and any open parley stay frozen underneath.',
        'Press [[Tab]] again (or click Return / Find Me) to snap back with zero reload, provided you did not advance time or travel elsewhere.',
      ] },
      { heading: 'Looking vs Travelling', body: [
        'Keys [[1]]–[[7]] switch atlas modes: Terrain, Kingdoms, Duchies, Counties, Economy (food bands), Faith, and War (reported sightings). Unheard-of lands stay bare.',
        'Clicking a distant county or town only moves your eyes, not your body; places you only look at appear dim and empty until you travel there.',
        'To travel, click Travel to…, [[Right-click]] a place on the atlas, right-click your horse, or unfold the map in Satchel ([[I]]). Pick mount, companions, guards, rations, and nightly stops.',
      ] },
    ],
  },
  {
    id: 'sneaking_and_light', categoryId: 'basics', title: 'Sneaking, Darkness & Candles',
    summary: 'Move unseen with V, mind sound and sightlines, and carry real light in dark rooms.',
    keywords: ['sneak', 'stealth', 'candle', 'lantern', 'dark', 'light', 'satchel', 'v'],
    sections: [
      { heading: 'Skulking Unseen', body: [
        'Press [[V]] (or click Sneak beside the clock cluster) to skulk unseen until spotted or you stand tall again.',
        'Sight breaks stealth and noise where none belongs draws suspicion; knocking, hailing, or speaking announces you.',
      ] },
      { heading: 'Darkness & Carried Light', body: [
        'Unlit rooms hide faces — strangers in pitch darkness appear as unidentified dark figures until light reaches them or you know them.',
        'Light or snuff room candles, or light a candle or lantern from Satchel ([[I]]). Carried lights burn down over game minutes and household stores restock daily.',
      ] },
    ],
  },
  {
    id: 'parley_words_and_chips', categoryId: 'people', title: 'Parley: Words vs Action Chips',
    summary: 'Typed prose is flavour; armed action chips move coin, bodies, offers, and orders.',
    keywords: ['parley', 'talk', 'chips', 'offer', 'attempt', 'command', 'whisper', 'backspace', 'consent'],
    sections: [
      { heading: 'Words Are Flavour; Chips Act', body: [
        '[[Right-click]] a soul and pick Talk. Type in the pen and press [[Enter]] ([[Shift+Enter]] for a new line).',
        'Typing "I give her a coin" or *kisses him* never alters the world by itself. Open the tabs above the pen — Action, Body, Emote, Offer, Attempt, Command, and Matters — to arm chips before sending.',
        'Offer proposes gifts, coin, or affection (they decide whether to accept). Attempt rolls persuade, deceive, pry, intimidate, bribe, or haggle. Command orders those with reason to obey. Matters docks live asks and cases.',
      ] },
      { heading: 'Voice, Groups & Leaving', body: [
        'Toggle Voice to whisper so only your talk hears; outdoors normal speech carries ~20 paces, indoors the whole room hears. Click a rail card in a group to address one soul.',
        'Use [[Alt+C]] for eye-level camera and — to fold the panel without ending the talk. Leave with [[Backspace]] or Take Leave — [[Esc]] folds drawers or pauses. Consent always belongs to the other soul.',
      ] },
    ],
  },
  {
    id: 'people_reputation_and_news', categoryId: 'people', title: 'Memory, Values & Travelling News',
    summary: 'Souls judge you by their own values, strangers start unnamed, and news rides on real feet and couriers.',
    keywords: ['dossier', 'esteem', 'values', 'traits', 'gossip', 'letters', 'couriers', 'portraits', 'faces'],
    sections: [
      { heading: 'Souls, Values & Strangers', body: [
        'Everyone remembers your deeds and judges them by their own values — a ruthless act may appal a kind priest while impressing a hard knight.',
        'Strangers appear only by role ("a miller") until you hear their name; spend real time with someone to fill out their Dossier. Hidden traits and secrets never reveal themselves for free.',
      ] },
      { heading: 'News, Letters & Portraits', body: [
        'There are no magic realm pop-ups. In your keep a servant walks up to tell you; from afar gossip spreads person to person and letters ride on real couriers taking days.',
        'Write letters at a writing desk or from a dossier or Matters card. Painted portraits render in batches while you sleep (or via Settings → Paint now).',
      ] },
    ],
  },
  {
    id: 'love_marriage_and_kin', categoryId: 'people', title: 'Courtship, Marriage & House',
    summary: 'Matches are formal contracts with real dowries, affairs become secrets, and children grow day by day.',
    keywords: ['marriage', 'courtship', 'dowry', 'family', 'house', 'affairs', 'pregnancy', 'children'],
    sections: [{ body: [
      'Press [[F]] for My House and family tree, [[T]] for The Court, and [[K]] for People I Know. Marriages are contracts with dowries paid house to house at the wedding; faith governs who may wed and how unions end.',
      'Souls fall in love on their own. An affair with someone married is a secret that can be witnessed or leveraged. Pregnancy is suspected at two months, known at three, told selectively, and shows at five; children age daily.',
    ] }],
  },
  {
    id: 'self_and_household', categoryId: 'household', title: 'Your Self, Vitals & Page',
    summary: 'Watch Health, Energy, Stress, and Piety on your lord card, and summon your page on foot for errands.',
    keywords: ['vitals', 'health', 'energy', 'stress', 'piety', 'page', 'handmaid', 'household', 'dossier'],
    sections: [{ body: [
      'Open your Dossier with [[C]] or your portrait ring. Hover your Health, Energy, Stress, and Piety bars (or condition chips) to see what eases or worsens each; neglect rest or wounds and you grow Exhausted or Frail.',
      'Cooks, maids, guards, nursemaids, and officers keep real routines. Click the Page button beside your purse to call your page or handmaid on foot to fetch people, arrange appointments, and carry errands.',
    ] }],
  },
  {
    id: 'time_and_span', categoryId: 'household', title: 'Time, Sleep & The Span Book',
    summary: 'The clock moves when you act; waits of a day or more open the Span book while midnight turns the realm.',
    keywords: ['time', 'space', 'wait', 'sleep', 'bed', 'span', 'calendar', 'midnight', 'h'],
    sections: [
      { heading: 'Advancing Time', body: [
        'The calendar does not run while you sit idle, though your household still walks rooms and talks around you. Walking, talking, reading, waiting, sleeping, and travelling advance the clock.',
        'Press [[Space]] for one minute, open Wait (the hourglass) for hours or "Until half an hour before…" your next sitting, or [[Right-click]] a bed to sleep. Press [[H]] or click the date for the Calendar.',
      ] },
      { heading: 'The Span & Midnight', body: [
        'Waiting a day or more opens the Span book: choose what fills your days and what should wake you; letters and emergencies interrupt early. Each midnight turns harvests, weather, wars, marriages, and plots across the realm.',
      ] },
    ],
  },
  {
    id: 'succession_and_death', categoryId: 'household', title: 'Illness, Death & Succession',
    summary: 'Everyone ages and dies; when your reign ends, you carry on as your heir.',
    keywords: ['death', 'heir', 'succession', 'regent', 'sickbed', 'wound', 'physician'],
    sections: [{ body: [
      'Every soul ages and dies, you included. Most natural deaths come after days in a sickbed, leaving time for farewells. Wounds and illness need rest abed or a physician.',
      'When you die, play passes to your heir via the Succession screen; if the heir is underage, a regent rules until they come of age.',
    ] }],
  },
  {
    id: 'before_you_and_opening', categoryId: 'ruling', title: 'Before You (B) & Opening Crimes',
    summary: 'All waiting decisions gather in Before You — including your opening county trouble and Day-3 crime.',
    keywords: ['before you', 'matters', 'docket', 'petitions', 'day 3', 'opening crime', 'whodunnit', 'b'],
    sections: [{ body: [
      'Press [[B]] to open Before You: petitions, council advice, court cases, prisoners, diplomatic offers, and money troubles all wait here. Answering in person acts at once; answering from afar sends a letter that takes effect on arrival.',
      'Every fresh world begins with a live county problem, and around Day 3 a real crime in your keep is brought to you (missing treasury coin, forced strongbox, or chamber theft). You learn what was found, never who did it — inquire, audit, search chambers, or bring it to council.',
    ] }],
  },
  {
    id: 'council_and_moot', categoryId: 'ruling', title: 'The Council (N) & Friday Moot (M)',
    summary: 'Council sits Mon & Wed at 9am in the council hall; the Moot sits Fri at 9am in the great hall.',
    keywords: ['council', 'chancellor', 'marshal', 'steward', 'spymaster', 'moot', 'court', 'trial', 'n', 'm'],
    sections: [
      { heading: 'The Council (N)', body: ['Your Chancellor, Marshal, Steward, and Spymaster sit every Monday and Wednesday at 9am in the council hall. Walk in to chair, put matters before them, hear debate, and break ties — or read their advice later in [[B]]. Press [[N]] for seats, errands, and envoys.'] },
      { heading: 'The Friday Moot (M)', body: ['Crimes seen or reported come up at the moot every Friday at 9am in the great hall. Weigh testimony, set fines or sentences, and deal with prisoners (a noble may demand trial by combat). Press [[M]] to open the court leaf inside Deeds.'] },
    ],
  },
  {
    id: 'economy_and_coin', categoryId: 'ruling', title: 'Economy (G), Stores & Desk Books',
    summary: 'Real silver £/s/d, 1st-of-month rents & wages, September harvests, county works, and desk ledgers.',
    keywords: ['economy', 'coin', 'silver', 'rents', 'wages', 'food', 'harvest', 'works', 'ledger', 'muster roll', 'g'],
    sections: [
      { heading: 'Silver, Wages & Harvests', body: [
        'Money is silver pennies (12d = 1s, 20s = £1), every penny kept in a real purse or chest. On the 1st of each month your steward collects rents and pays wages — unpaid staff grow sour and leave.',
        'Grain harvests every September and feeds your county week by week; a bad summer brings dearth. County works (mills, granaries, walls, barracks) pay in monthly instalments and consume timber, stone, and tools.',
      ] },
      { heading: 'Physical Statecraft Books', body: [
        'Your Ledger and Muster Roll are real books on desks in your keep (steward’s room, solar, war room, or council hall) that you can inspect, carry, or leave.',
        'The Ledger records reconciled book balance rather than live chest coin — counting the physical treasury chest or auditing a steward can reveal shortfalls or cooked books, and rival books can be copied or stolen.',
      ] },
    ],
  },
  {
    id: 'deeds_and_beliefs', categoryId: 'law_secrets', title: 'Deeds (L) & Your Own Belief',
    summary: 'Track every act and rumour you know with no truth oracle — Believe, Undecided, or Disbelieve is your own judgement.',
    keywords: ['deeds', 'rumours', 'hearsay', 'believe', 'disbelieve', 'cases', 'testimony', 'l'],
    sections: [{ body: [
      'Press [[L]] for Deeds: wrongs, your own life, and realm events sorted by People or Deeds, with open cases pinned under In hand.',
      'There is no truth oracle: hearsay looks identical to truth until you verify it through witnesses, audits, or searches. Marking a secondhand deed Believe, Undecided, or Disbelieve weighs it in your own book without changing what others think or what really happened.',
    ] }],
  },
  {
    id: 'intrigue_and_spies', categoryId: 'law_secrets', title: 'Intrigue (P), Plots & Leverage',
    summary: 'Hatch schemes, weigh backers against leak risk, plant spies abroad, and use secrets carefully.',
    keywords: ['intrigue', 'plots', 'schemes', 'spies', 'spymaster', 'blackmail', 'secrets', 'p'],
    sections: [{ body: [
      'Press [[P]] for the Intrigue Book. Plot to poison or ambush a rival, turn a council, blacken a name, or unseat a ruler — every helper recruited strengthens the scheme while raising leak risk.',
      'Your Spymaster places agents and buys informers in other courts. Known secrets can be leveraged for blackmail by parley or letter, though getting caught at blackmail is a crime of its own.',
    ] }],
  },
  {
    id: 'vampirism', categoryId: 'law_secrets', title: 'Blood, Thirst & Sunlight',
    summary: 'Manage monthly Blood thirst, avoid unshielded daylight outdoors, and keep bites unseen.',
    keywords: ['vampire', 'blood', 'thirst', 'sun', 'sunlight', 'sun-sick', 'bite', 'feeding'],
    requires: 'vampire',
    sections: [{ body: [
      'Your fifth vital — Blood — empties across a full month (Parched, then Ravenous; at zero your health wastes away daily). Feed on a living soul by force or consent in parley; a seen bite exposes your nature to the law.',
      'Direct unshielded sunlight outdoors inflicts Sun-sick and −2 Health per hour. Shelter indoors or travel under heavy overcast, rain, or snow (check the sky readout beside the clock). Your body stopped ageing when turned.',
    ] }],
  },
  {
    id: 'witchcraft', categoryId: 'law_secrets', title: 'Witchcraft, Crafts & Covens',
    summary: 'Brew white, grey, and dark crafts in hidden workrooms, weigh faith-split law, and form covens.',
    keywords: ['witch', 'witchcraft', 'coven', 'herbs', 'brewing', 'poppet', 'poison', 'divination', 'ward'],
    requires: 'witchcraft',
    sections: [{ body: [
      'Forage wild simples, fen nightshade, or grave moss to brew in a still room, kitchen, or hut: herbal remedies, sleep draughts, moon tea, herb wards, slow poison, wax hex poppets, loose-tongue cordials, and moonlit divination. Use, give, covertly slip, or place crafted items from Satchel ([[I]]).',
      'Dark crafts drain energy, stress, and piety — sharply under strict faiths. Build deep trust to initiate allies and form a coven (2–6 witches). Strict church-court counties prosecute witchcraft fiercely, while tolerant faiths judge dark maleficia more than folk remedies.',
    ] }],
  },
  {
    id: 'towns_and_trade', categoryId: 'world_pastimes', title: 'Towns (O), Shops, Markets & Inns',
    summary: 'Walk your streets with Z roof labels, trade at counters and stalls, lodge at inns, and confirm reeves.',
    keywords: ['towns', 'shops', 'market', 'inn', 'tavern', 'dice', 'reeve', 'z', 'o'],
    sections: [{ body: [
      'Press [[O]] for your home county’s Towns book and reeves’ accounts (towns elect a reeve or mayor each September). On the street, hold [[Z]] for building names over roofs or use "The town’s places" (top-left) to walk anywhere.',
      'Click a building once to inspect and again to enter. Trade or commission tailored goods at shop counters; open-air stalls share stock by trade and you haggle with the market warden. Inns offer rooms, food, drink, and dice.',
    ] }],
  },
  {
    id: 'military_and_siege', categoryId: 'world_pastimes', title: 'War (X), Armies & Sieges',
    summary: 'Raise levies, press claims, command hosts in the field, and endure or break a siege.',
    keywords: ['war', 'military', 'army', 'levies', 'knights', 'siege', 'sally port', 'prisoners', 'ransom', 'x'],
    sections: [{ body: [
      'Press [[X]] for the Military book: muster rolls, household knights, claims, active wars, and prisoners/ransoms. Wars follow claims, raids, or broken oaths — usually after hearing the council.',
      'Ride with your host to command field battles via the War strip, and check War map mode ([[7]]) for reported sightings. Under siege, gates close and post stops; order a night sortie or try the sally port.',
    ] }],
  },
  {
    id: 'gatherings_and_pastimes', categoryId: 'world_pastimes', title: 'Feasts, Hunts & Tournaments',
    summary: 'Host rank-worthy feasts, proclaim tournaments, ride on hunts, and take everyday pastimes.',
    keywords: ['feast', 'hunt', 'tournament', 'joust', 'archery', 'melee', 'pastime', 'dice', 'gathering'],
    sections: [{ body: [
      'From Economy ([[G]]) → Household, host Feasts (Modest to Lavish — falling below rank expectation insults guests, and feasting during dearth sparks unrest), proclaim Local, Grand, or Royal Tournaments, or arrange a Grand Hunt.',
      'Tournaments run archery, joust brackets, grand melee, favours, and wagers in the Tournament Folio; hunts gather riders in an open-air camp to track and face the quarry. For quieter hours, play tavern dice, read Satchel ([[I]]) books, or choose "Wait while doing…".',
    ] }],
  },
];

export const CONTEXTUAL_GUIDES: readonly ContextualGuide[] = [
  { id: 'first_parley', kicker: 'First Parley', title: 'Words Are Flavour; Chips Act', codexId: 'parley_words_and_chips', bullets: [
    'Type your own words and press [[Enter]] — they answer from live memory and mood.',
    'To give coin, touch, command, or persuade, open a tab above the pen (Offer, Attempt, Body, Command, Matters) and arm a chip.',
    'End a talk with [[Backspace]] or Take Leave; [[Esc]] folds drawers or pauses.',
  ] },
  { id: 'first_council_window', kicker: 'The Council', title: 'Your Four Officers', codexId: 'council_and_moot', bullets: [
    'Manage your Chancellor, Marshal, Steward, and Spymaster, plus errands abroad and envoys.',
    'Council sits live Mondays & Wednesdays at 9am in the council hall; missed sittings send advice to [[B]].',
  ] },
  { id: 'first_council_chamber', kicker: 'Council Chamber', title: 'Chairing the Sitting', codexId: 'council_and_moot', bullets: [
    'Put waiting matters before the board, hear each councillor argue, and call votes to break ties.',
    'Step out or Excuse yourself to leave — the council finishes without you and sends its counsel.',
  ] },
  { id: 'first_moot_hearing', kicker: 'Friday Moot', title: 'Judging Your Court', codexId: 'council_and_moot', bullets: [
    'Press witnesses, weigh hearsay against evidence, and speak doom — fines, gaol, clearing, or mercy.',
    'Noble defendants may demand trial by combat instead of your judgement.',
  ] },
  { id: 'first_deeds', kicker: 'Deeds Book', title: 'No Omniscient Truth Oracle', codexId: 'deeds_and_beliefs', bullets: [
    'Browse known wrongs, life milestones, and realm events by People or Deeds, with open cases under In hand.',
    'Hearsay looks like truth until verified — mark Believe, Undecided, or Disbelieve for your own judgement.',
  ] },
  { id: 'first_intrigue', kicker: 'Intrigue Book', title: 'Plots, Agents & Leverage', codexId: 'intrigue_and_spies', bullets: [
    'Recruiting backers makes a plot stronger, yet every extra soul raises the risk of a leak.',
    'Place spies through your Spymaster; blackmail leverages known secrets, though being caught is a crime.',
  ] },
  { id: 'first_economy', kicker: 'Economy Book', title: 'Silver, Stores & Works', codexId: 'economy_and_coin', bullets: [
    '12d = 1s, 20s = £1. Rents arrive and wages pay on the 1st of each month; grain harvests in September.',
    'Build county works in instalments, host feasts or tournaments from Household, and count the chest against your desk Ledger.',
  ] },
  { id: 'first_towns_book', kicker: 'Towns Book', title: 'Reeves & Home Markets', codexId: 'towns_and_trade', bullets: [
    'Review your home county’s towns, their reeves’ reported renders, and local market standings.',
    'Towns choose a reeve or mayor every September and may ask you to confirm them.',
  ] },
  { id: 'first_settlement', kicker: 'In Town', title: 'Streets, Shops & Inns', codexId: 'towns_and_trade', bullets: [
    'Hold [[Z]] for shop and hall names over roofs, or pick any place from "The town’s places" (top-left).',
    'Click a building once to inspect and again to enter; haggle with the market warden at open-air stalls.',
  ] },
  { id: 'first_military', kicker: 'Military Book', title: 'Levies, Claims & Sieges', codexId: 'military_and_siege', bullets: [
    'Review muster strength, household knights, claims, active wars, and ransoms for captives here.',
    'Ride with your host to command field battles; under siege you can sortie at night or try the sally port.',
  ] },
  { id: 'first_span', kicker: 'The Span Book', title: 'Turning Days at Once', codexId: 'time_and_span', bullets: [
    'Pick what fills your days and which notices should wake you before advancing the calendar.',
    'Urgent letters, sittings, and emergencies wake you early so nothing crucial slips past.',
  ] },
  { id: 'first_route_planner', kicker: 'Journey Planner', title: 'Charting a Real Road', codexId: 'maps_and_travel', bullets: [
    '[[Right-click]] places on the atlas to aim your road or add a waypoint, then pick mount, companions, guards, and rations.',
    'Choose inns or camps for each night; on the road you can ride on, halt, talk with companions, or skip to arrival.',
  ] },
  { id: 'first_letters', kicker: 'Letters & Couriers', title: 'Word Rides on Real Feet', codexId: 'people_reputation_and_news', bullets: [
    'Letters ride on real couriers across the map and take days — distant orders hold only once delivered.',
    'Write at a writing desk or straight from a dossier or Matters card.',
  ] },
  { id: 'first_sneak', kicker: 'Sneaking', title: 'Sight, Sound & Light', codexId: 'sneaking_and_light', bullets: [
    'You stay unseen until spotted, until noise draws eyes, or until you stand tall with [[V]].',
    'Knocking, hailing, or speaking gives you away; mind any lit candle in your hand.',
  ] },
  { id: 'first_gathering', kicker: 'Royal Gathering', title: 'Lists & Hunting Camp', codexId: 'gatherings_and_pastimes', bullets: [
    'Tournaments play archery, joust brackets, melee, favours, and wagers via the Tournament Folio.',
    'Hunts move from muster to tracking, quarry, and aftermath — rejoin via the War strip between phases.',
  ] },
  { id: 'first_vampire', kicker: 'The Blood', title: 'Thirst & Direct Sunlight', codexId: 'vampirism', requires: 'vampire', bullets: [
    'Your Blood vital drains across a month — feed on a living soul before growing Ravenous, and keep bites unseen.',
    'Direct unshielded sunlight outdoors inflicts Sun-sick and −2 HP/hour; shelter indoors or under heavy cloud/rain/snow.',
  ] },
  { id: 'first_witchcraft', kicker: 'The Craft', title: 'Brewing, Covens & Law', codexId: 'witchcraft', requires: 'witchcraft', bullets: [
    'Brew remedies, draughts, wards, or dark maleficia in a still room, kitchen, or hut from foraged herbs and moss.',
    'Dark crafts tax energy, stress, and piety — and strict church-court counties prosecute witchcraft fiercely.',
  ] },
];

export const PITFALL_ITEMS: readonly PitfallItem[] = [
  { problem: '“I can’t walk indoors.”', answer: '[[Right-click]] the floor and choose Move here. Left-clicking the floor indoors only stops you walking.' },
  { problem: '“I typed that I hugged or paid them, and nothing happened.”', answer: 'Typed prose and *asterisks* are flavour only. Open a tab above the pen (Offer, Attempt, Body, Command) to arm a chip before pressing [[Enter]].' },
  { problem: '“I clicked another town on the map, but nobody is there.”', answer: 'Clicking a place on the atlas only moves your eyes, not your body. Use Travel to… or [[Right-click]] on the map to plan a journey.' },
  { problem: '“Time isn’t moving.”', answer: 'The clock advances only when you act. Press [[Space]] for a minute, click Wait (the hourglass), or [[Right-click]] a bed to sleep.' },
  { problem: '“Esc didn’t leave the conversation.”', answer: '[[Esc]] folds an open drawer or opens the Pause Menu so you cannot quit a talk by accident. Use [[Backspace]] or Take Leave instead.' },
  { problem: '“I missed the Monday or Wednesday council.”', answer: 'Your councillors sat without you and sent their counsel afterwards — open Before You ([[B]]) to read and answer it.' },
  { problem: '“A room is full of floating cloaks.”', answer: 'The carved wooden figures for the souls in that room are still being shaped. Give it a moment and they will appear.' },
  { problem: '“How should I quit safely?”', answer: 'Always leave through [[Esc]] → Quit rather than the window X, so the engine folds your world save cleanly.' },
];

export function isSpoilerSatisfied(gate: SpoilerGate | undefined, flags: TutorialContextFlags): boolean {
  return !gate || (gate === 'vampire' ? flags.isVampire === true : flags.hasWitchcraft === true);
}
export function visibleCodexEntries(flags: TutorialContextFlags): CodexEntry[] {
  return CODEX_ENTRIES.filter((e) => isSpoilerSatisfied(e.requires, flags));
}
export function visibleContextualGuides(flags: TutorialContextFlags): ContextualGuide[] {
  return CONTEXTUAL_GUIDES.filter((g) => isSpoilerSatisfied(g.requires, flags));
}
export const getCodexEntryById = (id: string): CodexEntry | null => CODEX_ENTRIES.find((e) => e.id === id) ?? null;
export const getContextualGuideById = (id: string): ContextualGuide | null => CONTEXTUAL_GUIDES.find((g) => g.id === id) ?? null;
