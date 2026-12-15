"""PLACE NAMES (settlement-setting epic, naming phase, 2026-10-04) -- the ONE
registry that issues a new world's place names and guarantees that no full
place name repeats anywhere in it.

THE USER'S RULE: "I don't want to see a single place name repeat in the whole
world", and the scheme they chose: "[County or city name] beach/forest etc."
instead of a completely unique name per place. So there are two kinds of name:

  BASE names -- the places that are named for themselves: counties, duchies,
  kingdoms, the sea / lake / mountain cells and every village. Each is issued
  here and is unique across all of them ("Ashby" is a county OR a village OR
  "Ashby Sea", never two of them). The map generator's own draw
  (MapGenerator._generate_name, ~1,700 possible names and no dedup) is taken
  as the first candidate -- so the forge's random stream is exactly as it always
  was -- and when it is taken (or unusable) a crc32-keyed draw from the
  lexicon below answers instead.

  DERIVED names -- everything else is "<nearest base name> <Kind>": a
  wilderness point "Ashby Forest", a landmark "Dengate Lighthouse" (ALWAYS
  ending with its canonical BIOME_LOCATIONS kind), an inn "Ashby Inn", a mine
  "Ashby Iron Mine". A castle and a town are "<County> Castle/Keep" and
  "<County> Castle/Keep". A town or city has a bare name of its own, issued
  like a village's (`issue("Town" | "City")`; its kind is blob.kind). On a collision the NEXT-nearest base name is taken;
  only when every nearby base is taken does a plain qualifier go on (North /
  South / East / West by where the place lies from the nearest base, then
  Upper / Lower / Old / Great / Little / New), and last a numeral before the
  kind ("Ashby II Forest").

A registry belongs to ONE forge (the object a MapGenerator / POIGenerator
creates) and is NEVER a module global: probes forge several worlds in one
process. It draws nothing from `random` or `np.random`: every choice is
crc32-keyed, so the same world is always named the same way and the forge's
later draws never move.

Names are compared trimmed, with runs of spaces collapsed and case folded.

Nothing here PARSES a name for what a place is: every place stores its
canonical kind (blob.kind, and charter_subcategory on a wilderness structure),
and the readers take the kind first. The names keep their kind noun as the
last word so an OLD reader that still matches by name keeps working.
"""
import zlib

# ---------------------------------------------------------------------------
# The lexicon: stem + ending compounds ("Ash" + "by" -> "Ashby"), optionally
# behind a prefix ("Upper Ashby"). The legacy generator's own 34 roots and 16
# prefixes are all reachable here too.
# ---------------------------------------------------------------------------
STEMS = (
    "Ash", "Alder", "Ald", "Amber", "Arn", "Ax", "Bal", "Bar", "Bark", "Barrow", "Bat", "Bea", "Beech", "Bel",
    "Ben", "Bere", "Birch", "Black", "Blan", "Blythe", "Bol", "Bram", "Bran", "Brant", "Bre", "Brew", "Brin",
    "Brock", "Brom", "Buck", "Bur", "Cad", "Cal", "Calder", "Cam", "Car", "Cas", "Cat", "Chal", "Char", "Chil",
    "Clay", "Cliv", "Cold", "Col", "Cor", "Cos", "Cot", "Crane", "Crom", "Cross", "Crow", "Dag", "Dal", "Dan",
    "Dar", "Dart", "Daw", "Dear", "Den", "Der", "Dod", "Dor", "Dray", "Drew", "Dun", "Dur", "Eal", "Ear", "East",
    "Ebb", "Eden", "Edge", "Elm", "Elk", "Els", "Ely", "Ember", "Esk", "Ewe", "Fair", "Fal", "Far", "Fen", "Fern",
    "Fin", "Fir", "Flax", "Flint", "Fox", "Gal", "Gar", "Gat", "Gil", "Glen", "Gold", "Gor", "Grass", "Grey",
    "Grim", "Gull", "Had", "Hal", "Ham", "Har", "Hart", "Haw", "Hay", "Hazel", "Heath", "Hen", "Her", "Hex",
    "Hob", "Hol", "Hop", "Horn", "Hum", "Hun", "Hyde", "Ing", "Ire", "Iver", "Ivy", "Jar", "Kel", "Ken", "Kes",
    "Kil", "Kin", "Kirk", "Knap", "Lam", "Lan", "Lark", "Lath", "Lea", "Led", "Lin", "Lid", "Lock", "Long", "Lud",
    "Lyn", "Mal", "Man", "Mar", "Mat", "Maw", "Mead", "Mel", "Mer", "Mor", "Mos", "Mud", "Nar", "Nay", "Nor",
    "Oak", "Oat", "Orm", "Os", "Otter", "Oul", "Owl", "Pad", "Pal", "Par", "Pea", "Pen", "Pet", "Pike", "Pine",
    "Plum", "Pol", "Pot", "Quar", "Rad", "Ram", "Rave", "Red", "Reed", "Rich", "Rip", "Rob", "Rock", "Rod", "Rook",
    "Rush", "Rye", "Sal", "Sand", "Saw", "Scar", "Sed", "Sel", "Sha", "Shep", "Sher", "Sil", "Skip", "Slay",
    "Sloe", "Snow", "Sob", "Sol", "Sparr", "Spring", "Stan", "Star", "Staple", "Stoke", "Stour", "Sun", "Swan",
    "Syd", "Tal", "Tarn", "Tav", "Teal", "Tern", "Thistle", "Thorn", "Thur", "Tid", "Tor", "Tre", "Trent", "Tur",
    "Ul", "Up", "Val", "Vel", "Wad", "Wal", "War", "Wat", "Weald", "Wel", "Wend", "Wes", "Wex", "Whit", "Wil",
    "Win", "Wolf", "Wood", "Wor", "Wren", "Wych", "Yar", "Yarrow", "Yew", "York",
)

ENDINGS = (
    "ton", "by", "ford", "wick", "thorpe", "stead", "dale", "holm", "combe", "field", "wood", "ham", "burn",
    "bury", "worth", "hurst", "leigh", "mere", "ness", "wold", "fell", "beck", "crag", "garth", "gate", "haven",
    "moor", "shaw", "den", "ley", "cote", "low", "wall", "well", "stow", "minster", "borough", "brook", "cliff",
    "hythe", "marsh", "water", "sey", "stone", "ridge", "hope", "wyke", "land", "bourne", "side", "mouth", "head",
    "set", "ing", "hall", "bank",
)

PREFIXES = ("Great", "Little", "Upper", "Lower", "Old", "New", "North", "South", "East", "West", "High",
            "Nether", "Over", "Mid")

# The plain qualifiers a derived name takes when every nearby base is taken.
COMPASS = ("North", "South", "East", "West")
OTHER_QUALIFIERS = ("Upper", "Lower", "Old", "Great", "Little", "New")

# A generated base may not contain a word some old reader still matches a
# place's type or purpose by (poi_generator's "Town"/"Keep" promotion,
# generate_on_demand's "City" in name, travel_routing's city/town/village
# sizes, OCCUPATIONS' name rule, _purpose_built's keywords).
FORBIDDEN_FRAGMENTS = ("city", "town", "village", "castle", "keep", "inn", "tavern", "mine", "toll", "market",
                       "mill", "kennel", "tower", "gaol", "gatehouse", "church", "chapel", "forest", "plains",
                       "hills", "beach", "cliffs", "coast", "wetlands", "scrub", "riverbank", "sea", "lake",
                       "mount", "kingdom", "duchy", "county", "island", "continent")

_PLAIN_BLOCK = len(STEMS) * len(ENDINGS)
SPACE = _PLAIN_BLOCK * (1 + len(PREFIXES))     # every distinct base the lexicon composes

_ROMAN = ("II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV", "XV")

# How a base is dressed per node type: (prefix, suffix).
AFFIX = {
    "County": ("", ""), "Duchy": ("", ""), "Village": ("", ""),
    "Kingdom": ("Kingdom of ", ""), "Sea": ("", " Sea"), "Lake": ("", " Lake"), "Mountain": ("Mount ", ""),
}
KEYED_ATTEMPTS = 48


def norm(name):
    """The comparison form of a name: trimmed, spaces collapsed, case folded."""
    return " ".join(str(name or "").split()).casefold()


def _h(key, tag=""):
    return zlib.crc32(f"{key}|{tag}".encode("utf-8")) & 0xFFFFFFFF


def compose(index):
    """The `index`-th base of the lexicon (0 <= index < SPACE): the first
    block is the plain compounds, then one block per prefix."""
    index %= SPACE
    block, rest = divmod(index, _PLAIN_BLOCK)
    stem, ending = divmod(rest, len(ENDINGS))
    base = STEMS[stem] + ENDINGS[ending]
    return base if block == 0 else f"{PREFIXES[block - 1]} {base}"


def usable(base):
    """A base fit to name a place: bounded, no forbidden word inside it, no
    letter three times running."""
    if not base or len(base) > 22:
        return False
    low = base.lower()
    if any(f in low for f in FORBIDDEN_FRAGMENTS):
        return False
    run = 1
    for a, b in zip(low, low[1:]):
        run = run + 1 if a == b else 1
        if run >= 3:
            return False
    return True


def base_of(node_type, name):
    """The base word(s) of a map node's full name ('Mount Ashby' -> 'Ashby')."""
    pre, suf = AFFIX.get(node_type, ("", ""))
    base = " ".join(str(name or "").split())
    if pre and base.startswith(pre):
        base = base[len(pre):]
    if suf and base.endswith(suf):
        base = base[: -len(suf)]
    return base


def compass_of(origin, at):
    """North / South / East / West: where `at` lies from `origin`, by the
    dominant axis (north is -y, as everywhere in the world's maps)."""
    if origin is None or at is None:
        return None
    dx, dy = at[0] - origin[0], at[1] - origin[1]
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return None
    if abs(dx) >= abs(dy):
        return "East" if dx > 0 else "West"
    return "South" if dy > 0 else "North"


class PlaceNames:
    """One forge's names. Not thread-safe, not shared: make one per forge."""

    def __init__(self):
        self._full = set()       # norm(full name) of every name issued or reserved
        self._bases = set()      # norm(base) of every base issued or reserved
        self._calls = 0
        # What the probe reads: how the bases were found, and the worst search.
        self.stats = {"bases": 0, "legacy": 0, "keyed": 0, "scanned": 0, "numbered": 0,
                      "max_attempts": 0, "derived": 0, "next_nearest": 0, "qualified": 0,
                      "numeral": 0}

    # -- the registry ------------------------------------------------------
    def taken(self, name):
        return norm(name) in self._full

    def base_taken(self, base):
        return norm(base) in self._bases

    def reserve(self, name):
        """Claim a full name. False when it was already taken (nothing changes)."""
        k = norm(name)
        if not k or k in self._full:
            return False
        self._full.add(k)
        return True

    def release(self, name, node_type=None):
        """Give a full name (and, for a base type, its base) back."""
        self._full.discard(norm(name))
        if node_type is not None:
            self._bases.discard(norm(base_of(node_type, name)))

    def __len__(self):
        return len(self._full)

    def names(self):
        return sorted(self._full)

    def reserve_nodes(self, nodes):
        """Claim the names a map already carries (counties, duchies, kingdoms,
        seas, lakes, mountains -- and the wizard's chosen capital name, renamed
        onto its county before the POI pass). Their bases are claimed too."""
        for n in nodes or []:
            name = n.get("name")
            if not name:
                continue
            self.reserve(name)
            t = n.get("type")
            if t in AFFIX:
                self._bases.add(norm(base_of(t, name)))

    def adopt(self, nodes, node, new_name):
        """Rename a map node to a name the PLAYER chose (the wizard's capital
        name) and keep the rule: any OTHER node of `nodes` that already bears
        the same base (county, duchy, kingdom, sea, lake, mountain) is issued a
        fresh name instead -- the player's name always wins. Returns the nodes
        that were renamed."""
        t = node.get("type")
        self.release(node.get("name"), t)
        self.reserve(new_name)
        base_key = norm(base_of(t, new_name))
        self._bases.add(base_key)
        node["name"] = new_name
        renamed = []
        for other in nodes:
            ot = other.get("type")
            if other is node or ot not in AFFIX or not other.get("name"):
                continue
            if norm(base_of(ot, other["name"])) == base_key or norm(other["name"]) == norm(new_name):
                self.release(other["name"], ot)
                self._bases.add(base_key)          # still the player's
                other["name"] = self.issue(ot, key=f"{ot}|{base_key}|displaced")
                renamed.append(other)
        return renamed

    # -- base names --------------------------------------------------------
    def issue(self, node_type, key=None, preferred=None):
        """A new FULL name for a base-named place of `node_type`, its base
        unique across every county, duchy, kingdom, sea, lake, mountain and
        village of the world. `preferred` is the legacy generator's draw (a
        base): taken when free and usable. `key` keys the lexicon search (a
        crc32 key, never `random`); it defaults to the type and a call count."""
        pre, suf = AFFIX.get(node_type, ("", ""))
        self._calls += 1
        key = key if key is not None else f"{node_type}#{self._calls}"
        self.stats["bases"] += 1

        def _try(base):
            full = f"{pre}{base}{suf}"
            if not usable(base) or norm(base) in self._bases or norm(full) in self._full:
                return None
            self._bases.add(norm(base))
            self._full.add(norm(full))
            return full

        if preferred:
            got = _try(" ".join(str(preferred).split()))
            if got is not None:
                self.stats["legacy"] += 1
                self.stats["max_attempts"] = max(self.stats["max_attempts"], 1)
                return got
        # 1. keyed draws from the lexicon, 70% plain compounds
        for attempt in range(KEYED_ATTEMPTS):
            h = _h(key, f"draw{attempt}")
            if h % 10 < 7:
                idx = _h(key, f"plain{attempt}") % _PLAIN_BLOCK
            else:
                idx = _PLAIN_BLOCK * (1 + _h(key, f"pre{attempt}") % len(PREFIXES)) \
                    + _h(key, f"body{attempt}") % _PLAIN_BLOCK
            got = _try(compose(idx))
            if got is not None:
                self.stats["keyed"] += 1
                self.stats["max_attempts"] = max(self.stats["max_attempts"], attempt + 2)
                return got
        # 2. a full deterministic scan of the lexicon (a stride coprime to its
        #    size visits every base exactly once)
        stride = 7919 if SPACE % 7919 else 7907
        start = _h(key, "scan") % SPACE
        for step in range(SPACE):
            got = _try(compose(start + step * stride))
            if got is not None:
                self.stats["scanned"] += 1
                self.stats["max_attempts"] = max(self.stats["max_attempts"], KEYED_ATTEMPTS + step + 2)
                return got
        # 3. the lexicon is spent: the first usable base with a numeral
        seed_base = next(b for b in (compose(start + s) for s in range(SPACE)) if usable(b))
        for numeral in _ROMAN + tuple(str(n) for n in range(16, 100000)):
            got = _try(f"{seed_base} {numeral}")
            if got is not None:
                self.stats["numbered"] += 1
                return got
        raise RuntimeError("place names: no free name")          # unreachable

    # -- derived names -----------------------------------------------------
    def derive(self, bases, suffix, key, at=None):
        """The first free "<base> <suffix>". `bases` is [(base name, x, y)],
        NEAREST FIRST; `at` is the place's own (x, y). On a collision the
        next-nearest base is taken; when every one is taken a qualifier goes
        on (the compass word for where `at` lies from the nearest base, then
        the other compass words, then Upper / Lower / Old / Great / Little /
        New, rotated by `key`), and last a numeral before the kind. The name
        ALWAYS ends with `suffix`."""
        self.stats["derived"] += 1
        bases = [b for b in (bases or []) if b and b[0]]
        for i, (b, _x, _y) in enumerate(bases):
            name = f"{b} {suffix}"
            if self.reserve(name):
                if i:
                    self.stats["next_nearest"] += 1
                return name
        if not bases:
            bases = [(compose(_h(key, "lone") % SPACE), None, None)]
        near = bases[0]
        first = compass_of((near[1], near[2]) if near[1] is not None else None, at)
        rot = _h(key, "qual")
        others = [w for w in COMPASS if w != first]
        others = others[rot % len(others):] + others[: rot % len(others)]
        rest = OTHER_QUALIFIERS[rot % len(OTHER_QUALIFIERS):] + OTHER_QUALIFIERS[: rot % len(OTHER_QUALIFIERS)]
        quals = ([first] if first else []) + others + list(rest)
        for q in quals:
            for b, _x, _y in bases:
                if b.split(" ", 1)[0] == q:
                    continue          # "North North Dale"
                name = f"{q} {b} {suffix}"
                if self.reserve(name):
                    self.stats["qualified"] += 1
                    return name
        for numeral in _ROMAN + tuple(str(n) for n in range(16, 100000)):
            for b, _x, _y in bases:
                name = f"{b} {numeral} {suffix}"
                if self.reserve(name):
                    self.stats["numeral"] += 1
                    return name
        raise RuntimeError("place names: no free derived name")  # unreachable
