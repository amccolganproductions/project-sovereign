/**
 * Guided Opening Tour (5 chapters, 15 hands-on steps), world welcome copy,
 * and collapsible First-Week Compass (5 open milestones).
 * Every `highlightSelector` is verified against real DOM classes/attributes in `#ui`.
 */
import type { CompassMilestone, TutorialChapter, TutorialStep } from './types';

export const WORLD_WELCOME_COPY: Record<'tutoria' | 'tutrix' | 'custom', { kicker: string; title: string; body: string }> = {
  tutoria: {
    kicker: 'Tutoria · A Gentle Start',
    title: 'Welcome to Firstina',
    body: 'You are Count Begin of Firstina — twenty, unmarried, sworn to a duke, with your parents, brother, and sister living under your roof. A quiet Catholic county with modest coin: an easy seat for learning your household, council, and county.',
  },
  tutrix: {
    kicker: 'Tutrix · The Deep End',
    title: 'Welcome to Primerose',
    body: 'You are Queen Prima of Primerose — a widowed Norse sovereign of thirty-four with two small children, no liege above you, and a rich realm bordered by rival faiths. Your court is full of whispers, you keep a secret of your own, and many eyes watch you.',
  },
  custom: {
    kicker: 'A Forged Realm',
    title: 'Your Reign Begins',
    body: 'Every soul in your keep and county carries their own memory, loyalties, and ambitions. There is no script written for you — walk your halls, speak with your folk, and govern your realm as you choose.',
  },
};

export const TUTORIAL_CHAPTERS: readonly TutorialChapter[] = [
  { id: 'ch_keep', roman: 'I', title: 'Your Keep & Controls', summary: 'Camera, right-click walking, storeys, cutaway walls, and furnishings.' },
  { id: 'ch_self', roman: 'II', title: 'Your Self, Time & Page', summary: 'Your dossier, vitals, silver purse, how time passes, and your page.' },
  { id: 'ch_parley', roman: 'III', title: 'Parley — Words vs Deeds', summary: 'Talking to souls, arming real action chips, and taking your leave.' },
  { id: 'ch_ruling', roman: 'IV', title: 'Ruling Your House & Realm', summary: 'Before You, the Council, desk statecraft books, Economy, and Deeds.' },
  { id: 'ch_maps', roman: 'V', title: 'Looking vs Travelling', summary: 'The instant Map Overlay, atlas modes, zero-reload return, and towns.' },
];

export const TUTORIAL_STEPS: readonly TutorialStep[] = [
  // Ch. I — Your Keep & Controls
  {
    id: 'look_and_walk',
    chapterId: 'ch_keep',
    title: 'Look around & walk your hall',
    instruction: 'Pan with [[W]] [[A]] [[S]] [[D]] (or arrows), turn with [[Q]] / [[E]] or [[Right-drag]], then [[Right-click]] the floor and pick Move here.',
    tip: 'Indoors, left-clicking the floor only stops you walking — right-click is how you move and act.',
    codexId: 'controls_and_camera',
    completeOn: ['player_walk'],
  },
  {
    id: 'storeys_and_walls',
    chapterId: 'ch_keep',
    title: 'Storeys & cutaway walls',
    instruction: 'Change floors with [[PgUp]] / [[PgDn]] (or the right-edge floor strip), or cycle wall cutaway with [[U]] or the wall toggle.',
    tip: 'Number keys [[1]]–[[9]] jump directly to a storey from the ground up, and [[0]] drops to the cellar.',
    highlightSelector: '.wall-mode',
    codexId: 'controls_and_camera',
    completeOn: ['floor_or_wall'],
  },
  {
    id: 'interact_world',
    chapterId: 'ch_keep',
    title: 'Furnishings & Gesture Wheel',
    instruction: '[[Right-click]] a bed, chair, desk, wardrobe, or book to see what it offers — or [[Middle-click]] yourself or a furnishing for the Gesture Wheel.',
    tip: 'Middle-clicking another soul opens physical gestures too, such as bowing, embracing, or offering an arm.',
    codexId: 'controls_and_camera',
    completeOn: ['world_interact', 'open_wardrobe', 'sleep_bed'],
  },
  // Ch. II — Your Self, Time & Page
  {
    id: 'dossier_and_vitals',
    chapterId: 'ch_self',
    title: 'Your Dossier, vitals & purse',
    instruction: 'Press [[C]] or click your portrait ring (bottom-left) to open your Dossier. Hover your vitals bars to see what eases them, and check your silver purse.',
    tip: 'Strangers keep their traits and secrets hidden until you spend real time with them; your own sheet shows who you are.',
    highlightSelector: '.hud-portrait-btn',
    codexId: 'self_and_household',
    completeOn: ['open_dossier'],
  },
  {
    id: 'clock_and_time',
    chapterId: 'ch_self',
    title: 'How time turns & the Calendar',
    instruction: 'Time moves when you act: press [[Space]] for one minute, open Wait (the hourglass), or press [[H]] (or click the date) for the Calendar.',
    tip: 'Your household still walks rooms and talks while you stand still. Waiting a day or more opens the Span book.',
    highlightSelector: '.hud-timecap',
    codexId: 'time_and_span',
    completeOn: ['advance_time', 'open_calendar'],
    suppressGuides: ['first_span'],
  },
  {
    id: 'call_page',
    chapterId: 'ch_self',
    title: 'Call your page',
    instruction: 'Click your Page button beside your purse on the lord card (bottom-left) to summon your page or handmaid.',
    tip: 'Your page walks to you on their own feet — never a teleport — to fetch people, carry notes, and run errands.',
    highlightSelector: '.hud-page-call',
    codexId: 'self_and_household',
    completeOn: ['call_page'],
  },
  // Ch. III — Parley — Words vs Deeds
  {
    id: 'start_parley',
    chapterId: 'ch_parley',
    title: 'Begin a parley',
    instruction: '[[Right-click]] anyone nearby (kin, a servant, or your page) and choose Talk to open a conversation.',
    tip: 'Indoors the room hears normal speech; outdoors anyone within ~20 paces hears. Use Voice to whisper.',
    codexId: 'parley_words_and_chips',
    completeOn: ['parley_open'],
    suppressGuides: ['first_parley'],
  },
  {
    id: 'words_and_chips',
    chapterId: 'ch_parley',
    title: 'Words are flavour; chips act',
    instruction: 'Type a line and press [[Enter]], AND open a tab above the pen (Action, Body, Emote, Offer, Attempt, Command, or Matters) to arm a chip.',
    tip: 'Typing "I hand her a coin" or *kisses him* never changes the world alone — only armed chips do real deeds.',
    highlightSelector: '.dlg-tabs',
    codexId: 'parley_words_and_chips',
    completeOn: ['parley_chip', 'parley_send'],
    suppressGuides: ['first_parley'],
  },
  {
    id: 'leave_parley',
    chapterId: 'ch_parley',
    title: 'Take your leave',
    instruction: 'End the talk with [[Backspace]] or click Take Leave in the parley header.',
    tip: '[[Esc]] folds an open drawer or pauses the game instead of ending a talk, so you never leave by mistake.',
    highlightSelector: '.dlg-leave',
    codexId: 'parley_words_and_chips',
    completeOn: ['parley_leave'],
    suppressGuides: ['first_parley'],
  },
  // Ch. IV — Ruling Your House & Realm
  {
    id: 'before_you',
    chapterId: 'ch_ruling',
    title: 'Before You — your docket',
    instruction: 'Press [[B]] or click Before You on the bottom tab row for petitions, council advice, court cases, and your realm’s opening problem.',
    tip: 'Watch for a fresh crime brought around Day 3 — you learn what was found, never who did it, until you inquire.',
    highlightSelector: '.hud-center [data-tab="matters"]',
    codexId: 'before_you_and_opening',
    completeOn: ['open_matters'],
  },
  {
    id: 'council_and_books',
    chapterId: 'ch_ruling',
    title: 'The Council & desk books',
    instruction: 'Press [[N]] or click The Council to inspect your Chancellor, Marshal, Steward, and Spymaster, their seats, and their errands.',
    tip: 'Council sits Mondays & Wednesdays at 9am in the council hall. Your physical Ledger and Muster Roll also rest on desks in the keep.',
    highlightSelector: '.hud-center [data-tab="council"]',
    codexId: 'council_and_moot',
    completeOn: ['open_council'],
    suppressGuides: ['first_council_window'],
  },
  {
    id: 'economy_and_deeds',
    chapterId: 'ch_ruling',
    title: 'Economy & known Deeds',
    instruction: 'Press [[G]] for Economy (silver £/s/d, 1st-of-month rents & wages, grain stores) or [[L]] for Deeds (every act, rumour, and your own belief).',
    tip: 'In Deeds, Believe / Undecided / Disbelieve marks your own judgement — there is no omniscient truth oracle.',
    highlightSelector: '.hud-center [data-tab="coffers"]',
    codexId: 'economy_and_coin',
    completeOn: ['open_economy', 'open_deeds'],
    suppressGuides: ['first_economy', 'first_deeds'],
  },
  // Ch. V — Looking vs Travelling
  {
    id: 'open_map_overlay',
    chapterId: 'ch_maps',
    title: 'Open the Map Overlay',
    instruction: 'Press [[Tab]] or click The Known World (top-left breadcrumb) to view the atlas without losing your room or conversation.',
    tip: 'While time stands still, your exact footing, postures, and live parley remain frozen untouched beneath the map.',
    highlightSelector: '.breadcrumb .crumb-link',
    codexId: 'maps_and_travel',
    completeOn: ['open_map_overlay'],
  },
  {
    id: 'map_modes',
    chapterId: 'ch_maps',
    title: 'Try the atlas map modes',
    instruction: 'Switch map modes with [[1]]–[[7]] (Terrain, Kingdoms, Duchies, Counties, Economy, Faith, War) or click the mode chips on the left.',
    tip: 'Clicking a distant county or town only moves your eyes, not your body — use Travel to… to actually go.',
    highlightSelector: '.map-modes',
    codexId: 'maps_and_travel',
    completeOn: ['map_mode_change'],
  },
  {
    id: 'return_or_step_out',
    chapterId: 'ch_maps',
    title: 'Return straight to your room',
    instruction: 'Press [[Tab]] again (or click Return / Find Me in the atlas leaf) to snap back to your room with zero reload.',
    tip: 'When you step out into town, hold [[Z]] on the street to show shop and hall names over their roofs.',
    highlightSelector: '.atlas-leaf .al-acts',
    codexId: 'maps_and_travel',
    completeOn: ['return_from_map', 'enter_settlement', 'roof_labels'],
  },
];

export const COMPASS_MILESTONES: readonly CompassMilestone[] = [
  { id: 'attend_council', title: 'Chair the Council', hint: 'Enter the council hall on Monday or Wednesday at 9am (Wait → half an hour before).', codexId: 'council_and_moot', completeOn: ['open_council_chamber'] },
  { id: 'visit_town', title: 'Visit your town', hint: 'Step out into your settlement, hold [[Z]] for roof names, and visit a shop or inn.', codexId: 'towns_and_trade', completeOn: ['enter_settlement', 'trade_or_inn', 'roof_labels'] },
  { id: 'sit_moot', title: 'Sit the Friday Moot', hint: 'Walk into the great hall at 9am on Friday to hear charges, weigh testimony, and speak doom.', codexId: 'council_and_moot', completeOn: ['open_moot_hearing'] },
  { id: 'sleep_or_span', title: 'Sleep abed or turn a Span', hint: '[[Right-click]] a bed to rest until morning, or Wait a day or week to open the Span book.', codexId: 'time_and_span', completeOn: ['sleep_bed', 'open_span'] },
  { id: 'plan_journey', title: 'Plan a road journey', hint: '[[Right-click]] a distant place on the atlas (or unfold the map in Satchel [[I]]) to chart a road.', codexId: 'maps_and_travel', completeOn: ['open_route_planner'] },
];

export function getChapterById(id: string): TutorialChapter | null {
  return TUTORIAL_CHAPTERS.find((c) => c.id === id) ?? null;
}

export function getStepIndexForChapter(chapterId: string): number {
  return TUTORIAL_STEPS.findIndex((s) => s.chapterId === chapterId);
}
