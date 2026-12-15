/**
 * WHAT A PLACE IS — the one table that resolves a structure's NAME to the
 * model family the county map draws it with, the kind it is called on hover
 * and the line its card reads (the County Atlas epic, design C).
 *
 * (Since the naming phase a new world's structure stores its kind and names
 * itself "<nearest place> <Kind>"; the kind is read first, and this table is
 * still keyed by it. An old world's bare-kind NAME resolves exactly as before.)
 *
 * The 32 wilderness landmark kinds are world-gen's BIOME_LOCATIONS
 * (backend poi_generator.py ~1695), plus the toll houses (db/tolls.py: a
 * bridge's, a march's, a mountain pass's tollgate). A name the table does not
 * know is matched by its words (a toll house carries its bridge's name) and,
 * failing that, drawn as a lone hut.
 *
 * The lines are NARRATION — what the place is, in the map's own voice —
 * never anyone's speech.
 */

export type Family =
  | 'hunter' | 'shepherd' | 'alpine' | 'fishing' | 'witch'
  | 'logging' | 'nomad' | 'pearl' | 'scavenger' | 'bandit'
  | 'farmstead' | 'pasture' | 'windmill' | 'watermill' | 'kiln'
  | 'ranger' | 'watchtower' | 'lighthouse' | 'ruins' | 'battlefield'
  | 'barrow' | 'cave' | 'cove' | 'quarry' | 'mineshaft' | 'monastery'
  | 'crag' | 'ferry' | 'peat' | 'saltpans' | 'shipwreck' | 'vineyard'
  | 'toll' | 'tollgate' | 'hut';

export interface LandmarkKind {
  family: Family;
  /** What the place is called on hover and on its card. */
  kind: string;
  /** One line of what the place is. */
  line: string;
}

export const LANDMARK_KINDS: Record<string, LandmarkKind> = {
  "Hunter's Cabin": { family: 'hunter', kind: "Hunter's cabin", line: 'A log cabin at the edge of the trees, hides stretched to dry beside the woodpile.' },
  "Shepherd's Hut": { family: 'shepherd', kind: "Shepherd's hut", line: 'A round stone hut and its fold, where the flock is penned on hard nights.' },
  'Alpine Cabin': { family: 'alpine', kind: 'Mountain cabin', line: 'A steep-roofed cabin high on the mountainside, built to shed the snow.' },
  'Fishing Shack': { family: 'fishing', kind: 'Fishing shack', line: 'A shack on stilts over the water, its nets hung out on the rack.' },
  "Swamp Witch's Hut": { family: 'witch', kind: "Witch's hut", line: 'A crooked hut on stilts in the fen. Folk cross themselves passing it.' },
  'Logging Camp': { family: 'logging', kind: 'Logging camp', line: 'Woodcutters fell and trim timber here and stack it for the haul.' },
  'Nomad Camp': { family: 'nomad', kind: 'Nomad camp', line: 'Round felt tents pitched for a season by people who do not stay.' },
  "Pearl Diver's Camp": { family: 'pearl', kind: "Pearl divers' camp", line: 'Lean-tos and drying racks on the shore, where divers work the beds.' },
  "Scavenger's Tent": { family: 'scavenger', kind: "Scavenger's tent", line: 'A patched tent beside a heap of whatever the country gives up.' },
  'Bandit Hideout': { family: 'bandit', kind: 'Bandit hideout', line: 'Dark tents among the rocks, out of sight of the road. Best avoided.' },
  Farmstead: { family: 'farmstead', kind: 'Farmstead', line: 'A farmhouse, its barn and its yard, working the open land.' },
  'Grazing Pasture': { family: 'pasture', kind: 'Grazing pasture', line: 'Fenced grazing and a field shelter, sheep on the grass.' },
  Windmill: { family: 'windmill', kind: 'Windmill', line: 'A windmill on the open ground, grinding the grain of the farms around it.' },
  Watermill: { family: 'watermill', kind: 'Watermill', line: 'A mill on the riverbank, its wheel turned by the stream.' },
  "Charcoal Burner's Kiln": { family: 'kiln', kind: "Charcoal burners' kiln", line: 'Turf-covered clamps smoulder for days, turning wood to charcoal for the forges.' },
  "Ranger's Outpost": { family: 'ranger', kind: "Rangers' outpost", line: 'A timber lookout above the trees, where the forest is watched.' },
  'Watchtower Ruin': { family: 'watchtower', kind: 'Ruined watchtower', line: 'A broken stone tower from older wars, still keeping its view.' },
  Lighthouse: { family: 'lighthouse', kind: 'Lighthouse', line: 'A tall tower on the coast, its fire lit to keep ships off the rocks.' },
  'Overgrown Ruins': { family: 'ruins', kind: 'Overgrown ruins', line: 'Tumbled walls and a standing arch, the trees grown up through them.' },
  'Ancient Battlefield': { family: 'battlefield', kind: 'Ancient battlefield', line: 'Cairns and standing stones mark where a battle was fought long ago.' },
  'Burial Mound': { family: 'barrow', kind: 'Burial mound', line: 'A long barrow of the old dead, its stone door shut.' },
  'Cave Entrance': { family: 'cave', kind: 'Cave', line: 'A dark mouth in the rock, running back into the hill.' },
  "Smuggler's Cove": { family: 'cove', kind: "Smugglers' cove", line: 'A hidden cove under a rock arch, a boat drawn up among the crates.' },
  Quarry: { family: 'quarry', kind: 'Quarry', line: 'Stone cut from the hillside in terraces, blocks stacked for the carts.' },
  'Mine Shaft': { family: 'mineshaft', kind: 'Mine shaft', line: 'A headframe over a shaft sunk into the mountain, its spoil heaped beside it.' },
  'Isolated Monastery': { family: 'monastery', kind: 'Monastery', line: 'A house of monks far from the towns: church, cloister and walls.' },
  Hermitage: { family: 'hut', kind: 'Hermitage', line: 'A solitary cell and shrine far from the roads, kept in silence and prayer.' },
  "Griffon's Peak": { family: 'crag', kind: 'Crag', line: 'A spire of rock with something nesting at its top. Shepherds keep away.' },
  'Ferry Crossing': { family: 'ferry', kind: 'Ferry crossing', line: 'A landing and a raft on a rope, where the river is crossed without a bridge.' },
  'Peat Bog': { family: 'peat', kind: 'Peat bog', line: 'Black cuttings in the bog, the turves stacked to dry for burning.' },
  'Salt Pans': { family: 'saltpans', kind: 'Salt pans', line: 'Shallow pans where the sea is let in and dried down to salt.' },
  Shipwreck: { family: 'shipwreck', kind: 'Shipwreck', line: 'The broken hull of a ship, cast up and left to the tides.' },
  // forged sites (backend sites.py), not BIOME_LOCATIONS kinds
  'Iron Bog': { family: 'peat', kind: 'Iron bog', line: 'Pits dug in the bog margin for its rust-brown ore, and a clay furnace smoking on the dry ground.' },
  Vineyard: { family: 'vineyard', kind: 'Vineyard', line: 'Terraced rows of trellised vines on a sunny slope beside a stone press-house.' },
};

const FALLBACK: LandmarkKind = { family: 'hut', kind: 'Lone building', line: 'A lone building out in the open country.' };

const TOLLGATE: LandmarkKind = { family: 'tollgate', kind: 'Pass tollgate', line: 'A stone gate across the mountain road, where a toll is taken from every traveller.' };
const BRIDGE_TOLL: LandmarkKind = { family: 'toll', kind: 'Bridge toll house', line: 'A toll house and its barrier at the bridge, where every crossing pays.' };
const ROAD_TOLL: LandmarkKind = { family: 'toll', kind: 'Toll house', line: 'A toll house and its barrier across the road, where every passing head pays.' };

/** A toll's kind, from the toll's own stored kind (the overworld's `tolls`:
 *  'pass' | 'bridge' | 'road') — never from its name. */
export function tollKindOf(kind: 'pass' | 'bridge' | 'road'): LandmarkKind {
  return kind === 'pass' ? TOLLGATE : kind === 'bridge' ? BRIDGE_TOLL : ROAD_TOLL;
}

/**
 * The kind of a structure. A new world's structure STORES what it is (`kind`:
 * the BIOME_LOCATIONS name, 'Toll House', or the pass tollgate's) and that is
 * read FIRST — its name ("Dengate Lighthouse") is a name, not a lookup key.
 * An old world's has no kind and is told by its name as it always was (an exact
 * name first, then its words).
 */
export function landmarkKindOf(name: string, kind?: string | null): LandmarkKind {
  if (kind) {
    const stored = LANDMARK_KINDS[kind];
    if (stored) return stored;
    const lowKind = kind.toLowerCase();
    if (/toll\s*gate|tollgate/.test(lowKind)) return TOLLGATE;
    if (/toll house/.test(lowKind)) return /bridge/i.test(name) ? BRIDGE_TOLL : ROAD_TOLL;
  }
  const exact = LANDMARK_KINDS[name];
  if (exact) return exact;
  const low = name.toLowerCase();
  if (/toll\s*gate|tollgate|pass toll|highland pass/.test(low)) return TOLLGATE;
  if (/toll house/.test(low)) return /bridge/.test(low) ? BRIDGE_TOLL : ROAD_TOLL;
  for (const [key, kindOf] of Object.entries(LANDMARK_KINDS)) {
    if (low.includes(key.toLowerCase())) return kindOf;
  }
  return FALLBACK;
}

/** The wilderness points: what their marker shows, what they are called. */
export interface BiomeKind {
  /** The marker's pennant, in the map's own landcover tones (made vivid). */
  colour: string;
  /** The small sign beside the cairn. */
  glyph: 'tree' | 'sheaf' | 'peak' | 'gorse' | 'reeds' | 'wave' | 'cliff' | 'summit' | 'none';
  kind: string;
  line: string;
}

export const BIOMES: Record<string, BiomeKind> = {
  Forest: { colour: '#3F6B34', glyph: 'tree', kind: 'Forest', line: 'Woodland, its paths known to foresters and few others.' },
  Plains: { colour: '#C7A64A', glyph: 'sheaf', kind: 'Plains', line: 'Open farmland and grazing under a wide sky.' },
  Hills: { colour: '#A7864F', glyph: 'peak', kind: 'Hills', line: 'Rolling hill country, sheep on the tops.' },
  Foothills: { colour: '#8F7F5E', glyph: 'peak', kind: 'Foothills', line: 'Broken ground where the hills climb toward the mountains.' },
  Mountainside: { colour: '#7E8590', glyph: 'summit', kind: 'Mountainside', line: 'High, bare ground on the mountain\'s flank.' },
  Mountain: { colour: '#6E7680', glyph: 'summit', kind: 'Mountain', line: 'A peak of the range, snow on its head for half the year.' },
  Scrubland: { colour: '#8A8F3E', glyph: 'gorse', kind: 'Scrubland', line: 'Gorse, heather and thin grazing.' },
  Wetlands: { colour: '#3F7A72', glyph: 'reeds', kind: 'Wetlands', line: 'Fen and reed-bed, where the ground is never quite dry.' },
  Riverbank: { colour: '#3E78A0', glyph: 'reeds', kind: 'Riverbank', line: 'The banks of the river, reeds and willows at the water.' },
  Cliffs: { colour: '#8C949C', glyph: 'cliff', kind: 'Cliffs', line: 'High cliffs over the sea, loud with gulls.' },
  Coastline: { colour: '#3F8FA0', glyph: 'wave', kind: 'Coastline', line: 'The shore, where the land meets the sea.' },
  Beach: { colour: '#D6BE7A', glyph: 'wave', kind: 'Beach', line: 'A beach of sand and shingle.' },
  Crossing: { colour: '#7A6A58', glyph: 'none', kind: 'Crossing', line: 'Where the road crosses the water.' },
  'Highland Pass': { colour: '#B0483A', glyph: 'summit', kind: 'Mountain pass', line: 'The road\'s way through the mountains.' },
};

/** A wilderness type the county map marks with a cairn. */
export function biomeOf(type: string): BiomeKind | null {
  return BIOMES[type] ?? null;
}

/** The kind line of the places that are not landmarks. `kind` is the place's
 *  stored kind (a new world's, read first); an old world's has none and its
 *  name decides, as it always did. */
export function placeKindName(type: string, name: string, kind?: string | null): string {
  switch (type) {
    case 'Fortification':
      return kind === 'Castle' || kind === 'Keep' ? kind : name.includes('Castle') ? 'Castle' : 'Keep';
    case 'Settlement':
      return kind === 'City' || kind === 'Town' ? kind : name.includes('City') ? 'City' : 'Town';
    case 'Village':
      return 'Village';
    case "Traveler's Inn":
      return 'Wayside inn';
    case 'Mine':
      return 'Mine';
    default:
      return biomeOf(type)?.kind ?? type;
  }
}
