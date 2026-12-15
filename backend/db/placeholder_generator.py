import uuid
import random
import re
import datetime
import json
import zlib

# A family home is full at the social-fabric full-mesh bound (home_doctor.HOUSE_CAP,
# acquaintance.ensure_social_fabric_met).
HOUSE_CAP = 12

MALE_NAMES = [
    "Wulfric", "Ealdred", "Harold", "Godwine", "Alfred", "Leofric", "Stigand", "Aethelgard", "Cerdic", "Edwin",
    "Robert", "William", "Richard", "Roger", "Geoffrey", "Walter", "Hugh", "Ralph", "Baldwin", "Gilbert",
    "Hakon", "Thorstein", "Sven", "Knut", "Harald", "Sigurd", "Olaf", "Ragnar", "Ivar", "Bjorn",
    "Donald", "Alan", "Conan", "Malcolm", "Duncan", "Kenneth", "Owen", "Griffith", "Llewelyn", "Rhys",
    # Anglo-Saxon
    "Beorn", "Eadric", "Osric", "Aelfric", "Cuthbert", "Godric", "Wystan", "Aldhelm", "Beorhtric", "Eadwig",
    "Oswald", "Wilfred", "Edgar", "Aethelstan", "Cynewulf", "Dunstan", "Oswin", "Brihtnoth", "Sebbi", "Frithwald",
    # Norman
    "Fulk", "Drogo", "Amaury", "Gervase", "Odo", "Payne", "Reynold", "Simon", "Warin", "Miles",
    "Nigel", "Ansel", "Guy", "Herbert", "Ivo", "Rainald", "Turold", "Waleran", "Engelram", "Bohemond",
    # Norse
    "Guthrum", "Halfdan", "Eirik", "Leif", "Rollo", "Skarde", "Toste", "Ulf", "Vali", "Arne",
    "Gorm", "Steinar", "Torvald", "Egil", "Ketil", "Njal", "Orm", "Rurik", "Snorri", "Valdemar",
    # Celtic / Welsh / Gaelic
    "Cadell", "Idwal", "Maredudd", "Bleddyn", "Cynan", "Angus", "Fergus", "Gowan", "Lachlan", "Murdoch",
    "Cadwgan", "Meurig", "Iorwerth", "Tewdwr", "Gruffydd", "Domnall", "Somerled", "Gilchrist", "Ewan", "Niall",
]

FEMALE_NAMES = [
    "Wærburh", "Eadgyth", "Edith", "Godiva", "Mildred", "Elfgifu", "Aethelflæd", "Hextilda", "Gunnhild", "Thora",
    "Matilda", "Eleanor", "Alice", "Adela", "Cecilia", "Constance", "Isabel", "Joan", "Emma", "Agnes",
    "Astrid", "Freya", "Ingrid", "Sigrid", "Helga", "Gudrun", "Solveig", "Ragnhild", "Ingeborg", "Yvaine",
    "Donaldina", "Isabella", "Morag", "Catriona", "Nest", "Gwenllian", "Angharad", "Maeve", "Fiona", "Siobhan",
    # Anglo-Saxon
    "Leofflaed", "Wulfrun", "Ealdgyth", "Godgifu", "Aelfthryth", "Beorhtgifu", "Cwenburh", "Sæthryth", "Osgyth", "Wilfreda",
    "Eadburh", "Hild", "Merewenna", "Cynethryth", "Frithuswith", "Ymma", "Leofgifu", "Beornwynn", "Ediva", "Sunngifu",
    # Norman
    "Avice", "Rohese", "Sybil", "Mabel", "Denise", "Hawise", "Lucy", "Maud", "Petronilla", "Beatrix",
    "Amice", "Basilia", "Gunnora", "Idonea", "Juliana", "Millicent", "Nichola", "Roheis", "Sarra", "Aline",
    # Norse
    "Bergljot", "Groa", "Halla", "Jorunn", "Ragna", "Signy", "Thyra", "Unn", "Yngvild", "Aslaug",
    "Bodil", "Dagny", "Estrid", "Gyda", "Hallveig", "Sigrun", "Svanhild", "Thordis", "Tofa", "Gerd",
    # Celtic / Welsh / Gaelic
    "Rhiannon", "Nesta", "Tangwystl", "Generys", "Bethoc", "Eithne", "Mairead", "Sorcha", "Una", "Gwladys",
    "Efa", "Marared", "Susanna", "Gwerful", "Lleucu", "Affraic", "Derbforgaill", "Finnguala", "Mor", "Sadb",
]

PEASANT_SURNAMES = [
    "Smith", "Miller", "Baker", "Carter", "Cooper", "Wright", "Fisher", "Shepherd", "Thatcher",
    "Forester", "Brook", "Green", "Atwood", "Underhill", "Webb", "Mason", "Potter",
    "Fletcher", "Tanner", "Weaver", "Chandler", "Cartwright", "Reeve", "Fowler", "Sawyer", "Turner",
    "Bridger", "Marsh", "Hayward", "Ashby", "Barlow", "Combe", "Dyer", "Ford", "Hale", "Norris",
]


def is_idlike_name(s):
    """True when a 'name' is actually an identifier (UUID, hex blob, char_ prefix)
    that leaked out of LLM output — never a real human name."""
    if not s or not s.strip():
        return True
    s = s.strip()
    try:
        uuid.UUID(s)
        return True
    except ValueError:
        pass
    if re.fullmatch(r"[0-9a-fA-F-]{16,}", s):
        return True
    return s.startswith("char_")

def generate_dob(age, current_date, rng=None):
    if not current_date:
        current_date = datetime.date(1066, 1, 1)
    _r = rng if rng is not None else random
    birth_year = current_date.year - age
    birth_month = _r.randint(1, 12)
    birth_day = _r.randint(1, 28)
    if (birth_month, birth_day) > (current_date.month, current_date.day):
        # The given age must HOLD today: a birthday still to come this year
        # would display one year under it — push the birth year back one.
        birth_year -= 1
    return datetime.date(birth_year, birth_month, birth_day)

# NO STRING COLUMN IS EVER LEFT OUT OF THIS MAP. Kuzu 0.11.3 scrambles a whole
# STRING column for every existing row when a node is INSERTED with that column
# NULL (omitted here, or a None parameter) after its values were all rewritten
# - the bug that damaged nine of eleven worlds' LocationNode text columns. The
# four at the end (values, soul, dynasty, council_of) were once omitted: on a
# world born from schema.py they have no DEFAULT, so every minted soul (a
# birth, a claimant, a hired courtier, a household) inserted them NULL. They
# are written as the empty list / '' that their readers already read a NULL as
# (all of them coalesce, `or`, or test truthiness: char_query.char_row_to_dict,
# coalesce(c.dynasty, ''), coalesce(c.council_of, ''), coalesce(c.soul, '')).
# Every other column omitted here carries a DEFAULT. null_insert_probe.py fails
# the build if a column is dropped again.
_INSERT_CHAR_SQL = """
        CREATE (c:Character {
            id: $id, name: $name, dob: $dob, gender: $gender, sexuality: $sex,
            health: $health, piety: $piety, stress: $stress, gold: 0, military_strength: 0,
            is_noble: $is_noble, is_placeholder: true, voice_profile: '',
            roles: $roles, goals: [], visible_traits: $vis, hidden_traits: $hid, physical_traits: $phys,
            physique: $physique,
            physical_description: '', personality_description: '', clothing: '', secret: '',
            values: [], soul: '', dynasty: $dynasty, council_of: ''
        })
    """


def insert_placeholder_char(conn, char_id, name, dob, gender, is_noble=False, roles=None,
                            visible_traits=None, hidden_traits=None, physical_traits=None,
                            sexuality=None, health=None, piety=None, stress=None,
                            physique=None, religion_id=None, dynasty=None, home_id=""):
    """Placeholder characters may carry PRE-ROLLED traits/stats (castle
    household staff do — deterministic drama seeds hang off them before any
    LLM enrichment). Callers that pass nothing get the old empty defaults —
    except the physique sheet, which every soul is born with (deterministic
    per id, so a re-insert rolls the same body).

    `religion_id` is the PUBLIC faith the caller is about to give this soul
    (physique.SECULAR for none): a man's sheet is then born with its beard.
    Without it the sheet has no facial_hair until the caller stamps it after
    assigning the faith (physique.stamp_facial_hair).

    `dynasty` is the soul's HOUSE (db/houses.py). Left out, a NOBLE takes the
    house his name names ("Count Baldwin of Fenwick" -> "of Fenwick") and
    anyone else ''. Never NULL."""
    params = _placeholder_params(
        conn, char_id, name, dob, gender, is_noble=is_noble, roles=roles,
        visible_traits=visible_traits, hidden_traits=hidden_traits,
        physical_traits=physical_traits, sexuality=sexuality, health=health,
        piety=piety, stress=stress, physique=physique, religion_id=religion_id,
        dynasty=dynasty)
    _write_placeholder(conn, params, religion_id)
    if home_id:
        hid = str(home_id)
        try:
            conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $hid",
                         {"cid": char_id, "hid": hid})
        except RuntimeError as exc:
            if "home_id" in str(exc):
                try:
                    conn.execute("ALTER TABLE Character ADD home_id STRING DEFAULT ''")
                    conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $hid",
                                 {"cid": char_id, "hid": hid})
                except Exception:
                    pass
            else:
                raise


_UNREAD = object()


def _placeholder_params(conn, char_id, name, dob, gender, is_noble=False, roles=None,
                        visible_traits=None, hidden_traits=None, physical_traits=None,
                        sexuality=None, health=None, piety=None, stress=None,
                        physique=None, religion_id=None, today=_UNREAD,
                        dynasty=None):
    """insert_placeholder_char's parameter row, built exactly as it always
    was. `today` is the GameState date when the caller has already read it
    (the batch form reads it once); otherwise it is read here, as before."""
    if sexuality is None:
        sexuality = "Asexual / Undeveloped" if (dob and (datetime.date(1066, 1, 1).year - dob.year < 13)) else "Heterosexual"
    if roles is None:
        roles = ["Resident"]
    if physique is None:
        from db.physique import roll_physique
        if today is _UNREAD:
            res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
            today = res.get_next()[0] if res.has_next() else datetime.date(1066, 1, 1)
        age = 30
        if dob:
            age = max(0, today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day)))
        _sheet = roll_physique(char_id, gender, age, list(physical_traits or []),
                               religion_id=religion_id, roles=roles,
                               is_noble=is_noble)
        # THE SKIN LINE (physique.py): settled as a FOUNDER at mint — a tanned
        # soul's hair is dark from its first sheet. A caller that then links
        # parents re-settles it from them (harmonise_skin_lines_db), which
        # starts again from the rolled values, so the order costs nothing.
        from db.physique import settle_founder_skin
        settle_founder_skin(_sheet, char_id,
                            albino="Albino" in (physical_traits or ()))
        physique = json.dumps(_sheet)
    params = {
        "id": char_id,
        "name": name,
        "dob": dob,
        "gender": gender,
        "sex": sexuality,
        "is_noble": is_noble,
        "roles": roles,
        "vis": list(visible_traits or []),
        "hid": list(hidden_traits or []),
        "phys": list(physical_traits or []),
        "physique": physique,
        "health": 80 if health is None else int(health),
        "piety": 50 if piety is None else int(piety),
        "stress": 0 if stress is None else int(stress),
        "dynasty": _house_at_mint(dynasty, name, is_noble),
    }
    return params


def _house_at_mint(dynasty, name, is_noble):
    """The dynasty a minted soul is written with (heraldry plan P1a): the
    caller's, else a noble's house from his name, else ''. Always a str."""
    if dynasty is not None:
        return str(dynasty)
    if not is_noble:
        return ""
    from db.houses import house_from_name
    return house_from_name(name)


def _vampire_mints(conn, params_list, today=None):
    """A soul minted with Vampire among its pre-rolled hidden traits keeps a
    vampire's body (vampires V1): through the one turning door
    (vampire.make_vampire — Strong, the turned age on its own stream), AFTER
    the row and its sheet are written. Everyone else: nothing."""
    try:
        from db import vampire as _vamp
        rows = [p for p in params_list if _vamp.is_vampire(p.get("hid"))]
        if not rows:
            return
        from db.generator import vampire_turned_age
        if today is None:
            res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
            today = res.get_next()[0] if res.has_next() else datetime.date(1066, 1, 1)
        for p in rows:
            dob = p.get("dob")
            age = 30
            if dob:
                age = max(0, today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day)))
            _vamp.make_vampire(conn, p["id"], today.toordinal() * 1440,
                               fresh=False,
                               turned_age=vampire_turned_age(p["id"], age))
    except Exception as exc:
        print(f"[placeholder] vampire body skipped: {exc}")


# The Character columns the insert names that an old or synthetic world may
# lack, and the DDL that adds each (a STRING[] takes no DEFAULT here, as in
# schema.POST_BIRTH_MIGRATIONS).
_LAZY_CHAR_COLS = {
    "physique": "STRING DEFAULT ''",
    "values": "STRING[]",
    "soul": "STRING DEFAULT ''",
    "dynasty": "STRING DEFAULT ''",
    "council_of": "STRING DEFAULT ''",
}


def _write_placeholder(conn, params, religion_id):
    """The insert itself, and the mint dress when the faith is known."""
    char_id = params["id"]
    healed = set()
    while True:
        try:
            conn.execute(_INSERT_CHAR_SQL, params)
            break
        except RuntimeError as exc:
            # A world whose Character table predates the physique sheet (or the
            # soul sheet, the council, the house name: old saves, probe-built
            # synthetic worlds): heal the column lazily and try again — the
            # established lazy-column pattern, once per missing column. The
            # ones that take a DEFAULT get `''`, so the healed column is itself
            # safe to leave out of a CREATE.
            missing = next((col for col in _LAZY_CHAR_COLS
                            if col in str(exc) and col not in healed), None)
            if missing is None:
                raise
            healed.add(missing)
            try:
                conn.execute(f"ALTER TABLE Character ADD {missing} {_LAZY_CHAR_COLS[missing]}")
            except Exception:
                pass
    _vampire_mints(conn, [params])
    # CLOTHES AS VALUES: a soul whose faith the caller already knows is
    # dressed at the mint, through outfit_store.wear() (the one writer).
    # Callers that set the faith AFTER the insert dress the soul there
    # (outfit_store.ensure_dressed, beside their beard stamp); anyone missed
    # is dressed by the runtime doctor at the next boot.
    if religion_id is not None:
        try:
            from db.outfit_store import ensure_dressed
            ensure_dressed(conn, char_id, faith=religion_id)
        except Exception as exc:
            print(f"[outfit] mint dress skipped for {char_id}: {exc}")


# The batch twin of _INSERT_CHAR_SQL: the same map, under the same rule.
_INSERT_CHARS_BATCH_SQL = """
        UNWIND $rows AS r
        CREATE (c:Character {
            id: r.id, name: r.name, dob: r.dob, gender: r.gender, sexuality: r.sex,
            health: r.health, piety: r.piety, stress: r.stress, gold: 0, military_strength: 0,
            is_noble: r.is_noble, is_placeholder: true, voice_profile: '',
            roles: r.roles, goals: [], visible_traits: r.vis, hidden_traits: r.hid, physical_traits: r.phys,
            physique: r.physique,
            physical_description: '', personality_description: '', clothing: '', secret: '',
            values: [], soul: '', dynasty: r.dynasty, council_of: ''
        })
    """


def insert_placeholder_chars(conn, rows):
    """insert_placeholder_char for many souls: `rows` are its keyword
    arguments (char_id, name, dob, gender, ...), in order. The same parameter
    rows (the same rolled sheets: the physique roll is a pure function of the
    id), written with one UNWIND per chunk instead of a statement each, and
    the game date read once. A row naming a religion_id (dressed at the
    mint), or a chunk the batch form cannot write, goes one at a time through
    the single-row path: slower, never different. No transaction: each
    statement auto-commits (the connection is shared across threads)."""
    if not rows:
        return
    res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    today = res.get_next()[0] if res.has_next() else datetime.date(1066, 1, 1)
    plain = [kw for kw in rows if kw.get("religion_id") is None]
    dressed = [kw for kw in rows if kw.get("religion_id") is not None]
    params = [_placeholder_params(conn, **kw, today=today) for kw in plain]
    for i in range(0, len(params), 500):
        chunk = params[i:i + 500]
        try:
            conn.execute(_INSERT_CHARS_BATCH_SQL, {"rows": chunk})
            _vampire_mints(conn, chunk, today)
        except Exception as exc:
            print(f"[placeholder] batched insert unavailable ({exc}) - one at a time")
            for p in chunk:
                have = conn.execute("MATCH (c:Character {id: $id}) RETURN c.id",
                                    {"id": p["id"]})
                if not have.has_next():
                    _write_placeholder(conn, p, None)
    for kw in dressed:
        insert_placeholder_char(conn, **kw)


# Occupation per functional-building subcategory: (master role, headcount).
# Headcount includes the master; extra heads are apprentices/hands.
OCCUPATIONS = {
    # Exact BIOME_LOCATIONS kinds (db/poi_generator.py) because lookup is first-substring-wins.
    "Logging Camp": ("Woodcutter", 3),
    "Charcoal Burner's Kiln": ("Charcoal Burner", 1),
    "Iron Bog": ("Bog-Iron Smelter", 1),
    "Fishing Shack": ("Fisherman", 1),
    "Ferry Crossing": ("Ferryman", 1),
    "Salt Pans": ("Salter", 2),
    "Ranger's Outpost": ("Forester", 1),
    "Grazing Pasture": ("Herdsman", 1),
    "Peat Bog": ("Peat Cutter", 1),
    "Pearl Diver's Camp": ("Pearl Diver", 2),
    "Quarry": ("Quarryman", 3),
    "Alpine Cabin": ("Alpine Herder", 1),
    "Nomad Camp": ("Drover", 2),
    "Scavenger's Tent": ("Scavenger", 1),
    "Tavern": ("Tavern Keeper", 2), "Great Tavern": ("Tavern Keeper", 1), "Inn": ("Innkeeper", 2), "Blacksmith": ("Blacksmith", 2),
    "Bakery": ("Baker", 2), "Weaver": ("Weaver", 1), "Alchemist": ("Alchemist", 1),
    "Cooper": ("Cooper", 1), "Carpenter": ("Carpenter", 2), "Tanner": ("Tanner", 1),
    "Barber-Surgeon": ("Barber-Surgeon", 1), "Jeweler": ("Jeweler", 1), "Scribe": ("Scribe", 1),
    "Tailor": ("Tailor", 1), "Draper": ("Draper", 1), "Mercer": ("Mercer", 1),
    "Fletcher": ("Fletcher", 1), "Glassblower": ("Glassblower", 1), "Potter": ("Potter", 1),
    "Brewery": ("Brewer", 2), "Storehouse": ("Warehouse Keeper", 1), "Granary": ("Granary Keeper", 1),
    "Stables": ("Stablemaster", 1), "Docks": ("Dockmaster", 2), "Fish Market": ("Fishmonger", 2),
    "Watermill": ("Miller", 1), "Windmill": ("Miller", 1), "Bank": ("Banker", 1),
    "Wellhouse": ("Well Warden", 1), "Bathhouse": ("Bathhouse Keeper", 1), "Infirmary": ("Physician", 2),
    "Poorhouse": ("Almoner", 1), "Prison": ("Jailer", 2), "Port Authority": ("Harbormaster", 1),
    "Customs House": ("Customs Officer", 1), "Dockyard": ("Shipwright", 2),
    "Lighthouse": ("Lighthouse Keeper", 1), "Gatehouse": ("Gate Guard", 2), "Armory": ("Armorer", 1),
    "Barracks": ("Watch Sergeant", 3), "Watchtower": ("Watchman", 2), "Church": ("Priest", 1),
    "Chapel": ("Chaplain", 1), "Monastery": ("Abbot", 3), "Shrine": ("Shrine Keeper", 1),
    "Cathedral": ("Bishop", 3), "Market": ("Market Warden", 2), "Town Hall": ("Town Clerk", 2),
    "City Hall": ("City Clerk", 2), "Guildhall": ("Guildmaster", 2), "Academy": ("Scholar", 2),
    # Two heads by design: one keeps the counter, one rides the post.
    "Post House": ("Postmaster", 2),
    # The sheriff's lockup (war epic M9): the gaoler and his turnkey.
    "County Gaol": ("Gaoler", 2),
    "Fisherman's Hut": ("Fisherman", 1), "Ferry House": ("Ferryman", 1), "Fishing Pier": ("Fisherman", 1),
    "Boathouse": ("Boatwright", 1), "Salt Pan": ("Salter", 1), "Stonecutter": ("Stonecutter", 1),
    "Masonry": ("Mason", 2), "Shepherd's Hut": ("Shepherd", 1), "Woodcutter's Cabin": ("Woodcutter", 1),
    "Charcoal Kiln": ("Charcoal Burner", 1), "Hunter's Cabin": ("Hunter", 1), "Apiary": ("Beekeeper", 1),
    # County POIs (structures generated on demand when first entered)
    "Keep": ("Castellan", 5), "Kennels": ("Kennelmaster", 2), "Smithy": ("Blacksmith", 2),
    "Mine": ("Mine Foreman", 2), "Tollgate": ("Toll Keeper", 1),
    # A bridge or march toll house (db/tolls.py): its blob names this
    # subcategory, so the keeper never hangs on a name match.
    "Toll House": ("Toll Keeper", 1),
    "Farmstead": ("Farmer", 2), "Hermitage": ("Hermit", 1), "Vineyard": ("Vintner", 2),
}


def landmark_keeper_sheet(structure_id, age=40, gender="Male", current_date=None):
    """The COMPLETE sheet a wilderness landmark's keeper is minted with (POI interiors P1, F1): visible traits to the
    adult count, hidden traits, physical traits, sexuality, health, piety, stress. generator.generate_character on the
    structure's own stream (`<id>|master`, boxed so the global stream is untouched), exactly as a castle's household is
    minted (household_generator._seeded_roll). The zones engine (db/landmark_zones.py) furnishes the room from the
    VISIBLE traits at the interior's mint; because the sheet is whole, the first conversation (main._ondemand_context
    keeps a pre-rolled sheet and only writes prose around it; trait_floor finds >= 2 traits and adds nothing) cannot
    contradict the room. The visible roll is the second draw of the stream and depends on the soul being an adult,
    never on gender or exact age, so the traits are a pure function of the structure id for any keeper of 14+."""
    import zlib
    from db.generator import generate_character
    state = random.getstate()
    random.seed(zlib.crc32(f"{structure_id}|master".encode("utf-8")) & 0xFFFFFFFF)
    try:
        mock = generate_character("Keeper", max(int(age), 20), gender, None, is_noble=False,
                                  current_date=current_date)
    finally:
        random.setstate(state)
    return {"visible_traits": list(mock.visible_traits), "hidden_traits": list(mock.hidden_traits),
            "physical_traits": list(mock.physical_traits), "sexuality": mock.sexuality,
            "health": mock.health, "piety": mock.piety, "stress": mock.stress}


def landmark_keeper_traits(structure_id):
    """The VISIBLE traits of a wilderness landmark's keeper (landmark_keeper_sheet's), a pure function of the structure
    id: the four an adult holds (the 10% independent trait counts as one of them), one pole each of four of
    traits.json's mutually exclusive axes."""
    return landmark_keeper_sheet(structure_id)["visible_traits"]


def _is_wild_landmark(conn, structure_id):
    """A PEOPLED built landmark under a wilderness point (a hunter's cabin, a lighthouse...): its keeper's traits are
    pre-rolled (landmark_keeper_sheet). Never raises."""
    try:
        from db import open_country
        res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.name, s.blob", {"id": structure_id})
        name, raw = res.get_next() if res.has_next() else ("", "")
        blob = json.loads(raw) if raw else {}
        blob = blob if isinstance(blob, dict) else {}
        # (an old world's landmark has no blob and is told by its name, as open_country.kind_of reads it)
        kind = open_country.kind_of(blob, name)
        if not kind or open_country.mode_of(kind) != "built" or open_country.is_unpeopled(blob, name):
            return False
        res = conn.execute("MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) RETURN p.type "
                           "ORDER BY p.id LIMIT 1", {"id": structure_id})
        return bool(res.has_next() and res.get_next()[0] in open_country.BIOMES)
    except Exception:
        return False


def generate_placeholder_staff(conn, structure_id, subcategory, current_date=None, seed_key=None):
    """
    Proprietor/staff for a functional (non-residential) building: a master of
    the trade plus apprentices/hands per OCCUPATIONS. They live where they
    work (M1: LOCATED_IN the structure; SLEEPS_AT is assigned separately).
    The master of a wilderness landmark is minted with a complete pre-rolled sheet
    (landmark_keeper_sheet).
    """
    if not current_date:
        current_date = datetime.date(1066, 1, 1)
    wild_keeper = _is_wild_landmark(conn, structure_id)

    role, headcount = OCCUPATIONS.get(subcategory, ("Keeper", 1))
    # One faith per workshop (masters and hands share a roof). Clergy of a
    # religious building keep the BUILDING's faith (blob override — a
    # diaspora synagogue in a Catholic town gets a Rabbi, not a Priest) and
    # their role title comes from that faith's clergy table.
    _CLERGY_RANK = {"Shrine": "shrine", "Chapel": "parish", "Church": "parish",
                    "Monastery": "monastic", "Cathedral": "prelate"}
    try:
        from db import religion as _religion
        from db import religion_catalog as _cat
        _bfaith = None
        _res = conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.blob",
                            {"id": structure_id})
        if _res.has_next():
            try:
                import json as _json
                _bfaith = (_json.loads(_res.get_next()[0] or "{}") or {}).get("faith")
            except Exception:
                _bfaith = None
        _state = _bfaith or _religion.county_faith(conn, structure_id)
        if subcategory in _religion.RELIGIOUS_SUBCATS:
            _faith = _state
            role = _cat.clergy_title(_state, _CLERGY_RANK[subcategory]) or role
        else:
            _faith = _religion.roll_faith(_state, f"staff|{structure_id}", urban=True)
    except Exception as _exc:
        print(f"[faith] staff roll failed for {structure_id}: {_exc}")
        _religion, _faith = None, None
    # A man is minted with his beard, from the faith he is about to be given
    # (no faith rolled -> none will be given -> the secular row).
    from db.physique import SECULAR as _NO_FAITH
    _beard_faith = _faith or _NO_FAITH
    # THE CHURCH'S STAMPED PEOPLE (db/clergy_gen.py). A county church head and
    # a city's bishop are minted at world-gen and wait at the settlement; this
    # is the moment their building is populated, so they walk in. A cathedral
    # that already has its stamped Bishop must not mint a SECOND one as its
    # master — the master slot is skipped (the hands still come).
    _skip_master = False
    if subcategory in ("Church", "Cathedral"):
        try:
            from db import clergy_gen as _clergy_gen
            _seated = _clergy_gen.seat_stamped(conn, structure_id, subcategory)
            _skip_master = (subcategory == "Cathedral"
                            and _clergy_gen.BISHOP_ROLE in _seated)
        except Exception as _exc:
            print(f"[clergy] seating the stamped clergy failed for {structure_id}: {_exc}")
    # THE SHERIFF (db/shire_session.py): the county town's Town Hall is where
    # the shire sits; its stamped sheriff walks in when the hall is staffed.
    if subcategory in ("Town Hall", "City Hall"):
        try:
            from db import shire_session as _shire_session
            _shire_session.seat_stamped(conn, structure_id, subcategory)
        except Exception as _exc:
            print(f"[shire] seating the stamped sheriff failed for {structure_id}: {_exc}")
    from db import workplace as _workplace
    if _workplace.has_table(conn):
        _r_pre = conn.execute(
            "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $sid}) "
            "WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.roles ORDER BY c.id",
            {"sid": structure_id},
        )
        while _r_pre.has_next():
            _pcid, _proles = _r_pre.get_next()
            _prole = next((x for x in (_proles or []) if x not in ("Resident", "Household", "Noble", "Player")), role)
            _workplace.set_workplace(conn, _pcid, structure_id, role=_prole)
    # Commuter/open-air workplaces anchor home in a real residential house; live-in shops stay at the structure.
    is_commuter = (subcategory in _workplace.COMMUTER_SUBCATS) and not wild_keeper
    parent_sid = None
    if is_commuter:
        _pr = conn.execute(
            "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $sid}) "
            "WHERE p.type IN ['Settlement', 'Village', 'Hamlet'] RETURN p.id ORDER BY p.id LIMIT 1",
            {"sid": structure_id},
        )
        parent_sid = str(_pr.get_next()[0]) if _pr.has_next() else None
    # seed_key: this building's own stream (raise_town), no global generator touched
    _srng = (random.Random(zlib.crc32(str(seed_key).encode("utf-8")) & 0xFFFFFFFF)
             if seed_key is not None else random)
    staff, master_house, touched_houses = [], None, set()
    for i in range(headcount):
        if i == 0 and _skip_master:
            continue
        cid = str(uuid.uuid4())
        gender = _srng.choice(["Male", "Female"])
        if i == 0:
            age = _srng.randint(28, 60)
            member_role = role
        else:
            age = _srng.randint(14, 30)
            member_role = f"{role}'s Apprentice" if headcount == 2 else f"{role}'s Hand"
        dob = generate_dob(age, current_date, rng=_srng)
        first = _srng.choice(MALE_NAMES if gender == "Male" else FEMALE_NAMES)
        name = f"{first} {_srng.choice(PEASANT_SURNAMES)}"
        sheet = (landmark_keeper_sheet(structure_id, age, gender, current_date)
                 if (i == 0 and wild_keeper) else {})
        insert_placeholder_char(conn, cid, name, dob, gender, roles=["Resident", member_role],
                                religion_id=_beard_faith, **sheet)
        if _faith:
            _religion.follow(conn, cid, _faith)
        home_loc, was_empty = structure_id, False
        if is_commuter and parent_sid:
            if seed_key is not None:
                # Deterministic raise order (raise_ride_probe RR5): pick the commuter's residential
                # house by deterministic hash independent of raise order, and if empty populate its
                # residential household first so raising house-then-shop and shop-then-house yield
                # identical populations in every building.
                def _fill_empty_house(hid):
                    from db import reeves as _reeves_c
                    if not _reeves_c.raise_house(conn, hid, current_date):
                        generate_placeholder_household(conn, hid, current_date, seed_key=f"{hid}|people")
                if i == 0:
                    picked = None
                    for _ in range(4):
                        cand, cand_empty = _workplace.pick_residential_house(
                            conn, parent_sid, prefer_empty=False,
                            seed_key=f"{structure_id}|home", deterministic=True)
                        if not cand:
                            break
                        if cand_empty:
                            _fill_empty_house(cand)
                            if _house_slots_left(conn, cand) <= 0:
                                continue
                        picked = cand
                        break
                    if picked:
                        home_loc, master_house = picked, picked
                else:
                    picked = master_house if (master_house and _house_slots_left(conn, master_house) > 0) else None
                    if not picked:
                        for _ in range(4):
                            cand, cand_empty = _workplace.pick_residential_house(
                                conn, parent_sid, prefer_empty=False,
                                seed_key=f"{structure_id}|hand|{i}", deterministic=True)
                            if not cand:
                                break
                            if cand_empty:
                                _fill_empty_house(cand)
                                if _house_slots_left(conn, cand) <= 0:
                                    continue
                            picked = cand
                            break
                    if picked:
                        home_loc = picked
            elif i == 0:
                picked, was_empty = _workplace.pick_residential_house(
                    conn, parent_sid, prefer_empty=True, seed_key=f"{structure_id}|home")
                if picked:
                    home_loc, master_house = picked, picked
            else:
                picked = master_house if (master_house and _house_slots_left(conn, master_house) > 0) else None
                if not picked:
                    picked, _ = _workplace.pick_residential_house(
                        conn, parent_sid, prefer_empty=False, seed_key=f"{structure_id}|hand|{i}")
                if picked:
                    home_loc = picked
        conn.execute(
            "MATCH (c:Character {id: $cid}), (s:LocationNode {id: $sid}) CREATE (c)-[:LOCATED_IN]->(s)",
            {"cid": cid, "sid": home_loc},
        )
        conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $hid", {"cid": cid, "hid": str(home_loc)})
        _workplace.set_workplace(conn, cid, structure_id, role=member_role)
        if home_loc != structure_id:
            if i == 0 and was_empty:
                generate_placeholder_household(conn, home_loc, current_date, leader_id=cid, seed_key=f"{home_loc}|people")
            touched_houses.add(home_loc)
        staff.append({"id": cid, "role": member_role, "age": age})
    if touched_houses:
        try:
            from db.sleep_assign import ensure_sleep_assignments
            for _hid in sorted(touched_houses):
                ensure_sleep_assignments(conn, _hid)
        except Exception:
            pass
    return staff


def _house_slots_left(conn, structure_id, leader_id=None):
    """Free family-home places left in `structure_id` (HOUSE_CAP once the
    structure has rooms; 0 on a bare roomless Structure stub). Counts living
    souls LOCATED_IN the structure or any of its rooms (LOCATED_IN does not
    nest), plus `leader_id`."""
    if not structure_id:
        return 0
    # A house whose rooms are not built yet is still a house: townsfolk live in
    # Structures whose rooms are raised lazily (the lot's first visit), and the
    # sleep pass beds them when the rooms come. Only the living count (11-12).
    living = set()
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id",
        "MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id",
    ):
        res = conn.execute(q, {"id": structure_id})
        while res.has_next():
            cid = res.get_next()[0]
            if cid:
                living.add(cid)
    if leader_id:
        living.add(leader_id)
    return max(0, HOUSE_CAP - len(living))


# Deaths minted while the death columns do not exist yet (the forge, inside its
# big injection transaction): written by flush_pending_deaths once the forge has
# run death_engine.ensure_schema AFTER its COMMIT. NEVER run that DDL here: Kuzu
# DDL inside an open transaction kills it ("No active transaction for COMMIT" -
# the forge's own note at its dead-before-the-start pass; opening_hook_probe G).
_PENDING_DEATHS = []


def _has_death_columns(conn):
    try:
        res = conn.execute("CALL table_info('Character') RETURN name")
        while res.has_next():
            if res.get_next()[0] == "died_on":
                return True
    except Exception:
        pass
    return False


def mark_dead_or_defer(conn, cid, died_on, cause):
    """Stamp `cid` dead with the death engine's own columns now when they
    exist (in play), else queue it for flush_pending_deaths (the forge)."""
    if _has_death_columns(conn):
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_dead = true, "
            "c.died_on = $d, c.death_cause = $cause",
            {"id": cid, "d": died_on, "cause": cause})
    else:
        _PENDING_DEATHS.append((cid, died_on, cause))


def flush_pending_deaths(conn):
    """The forge's half: after death_engine.ensure_schema, outside any txn."""
    n = 0
    while _PENDING_DEATHS:
        cid, died_on, cause = _PENDING_DEATHS.pop(0)
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_dead = true, "
            "c.died_on = $d, c.death_cause = $cause",
            {"id": cid, "d": died_on, "cause": cause})
        n += 1
    return n


def generate_placeholder_household(conn, structure_id, current_date=None,
                                   leader_id=None, seed_key=None, head_house=None):
    """`head_house` (reeves.py only, with `leader_id`): None = the ordinary house. 'village' = a
    village head's house: his spouse and kin only. 'town' = a town head's or a city mayor's
    house: spouse, an HEIR (the eldest child), a child of marrying age when the head's own age
    allows it (never forced), a Clerk who works at the hall, and two Servants. The clerk and
    servants are NOT kin (no parent/spouse edge, another surname): the town may choose them as
    its reeve (reeve_choosing.head_kin bars only the head's close kin, the rule b75e68ef kept
    after 93f0b321 reverted the first household over a resident wife being chosen)."""
    if not current_date:
        current_date = datetime.date(1066, 1, 1)
    if isinstance(current_date, datetime.datetime):
        current_date = current_date.date()

    existing_leader = leader_id is not None
    if not existing_leader:
        head_house = None
    staff_n = 3 if head_house == "town" else 0
    rng = (
        random.Random(zlib.crc32(str(seed_key).encode("utf-8")) & 0xFFFFFFFF)
        if seed_key is not None
        else random
    )

    def _new_cid(slot):
        if seed_key is None:
            return str(uuid.uuid4())
        for salt in range(64):
            raw = f"{seed_key}|{slot}" if salt == 0 else f"{seed_key}|{slot}|{salt}"
            cand = "ch_%08x" % (zlib.crc32(raw.encode("utf-8")) & 0xFFFFFFFF)
            have = conn.execute(
                "MATCH (c:Character {id: $id}) RETURN c.id", {"id": cand}
            )
            if not have.has_next():
                return cand
        return str(uuid.uuid4())

    def _place_in_house(cid):
        conn.execute("""
            MATCH (c:Character {id: $cid}), (s:LocationNode {id: $sid})
            CREATE (c)-[:LOCATED_IN]->(s)
        """, {"cid": cid, "sid": structure_id})
        if existing_leader:
            try:
                conn.execute(
                    "MATCH (c:Character {id: $cid}) SET c.home_id = $sid",
                    {"cid": cid, "sid": str(structure_id)},
                )
            except Exception:
                pass

    if existing_leader:
        res_l = conn.execute(
            "MATCH (c:Character {id: $id}) RETURN c.name, c.dob, c.gender",
            {"id": leader_id},
        )
        if not res_l.has_next():
            return []
        leader_name, leader_dob, leader_gender = res_l.get_next()
        leader_gender = leader_gender or "Male"
        if leader_dob:
            if isinstance(leader_dob, datetime.datetime):
                leader_dob = leader_dob.date()
            leader_age = max(
                0,
                current_date.year
                - leader_dob.year
                - ((current_date.month, current_date.day) < (leader_dob.month, leader_dob.day)),
            )
        else:
            leader_age = 35
        family_members = [
            {"id": leader_id, "gender": leader_gender, "age": leader_age, "role": "Leader"}
        ]
        has_kin = conn.execute(
            "MATCH (c:Character {id: $id})-[:MARRIED_TO|IS_PARENT_OF]-(:Character) "
            "RETURN c.id ORDER BY c.id LIMIT 1",
            {"id": leader_id},
        )
        if has_kin.has_next():
            return family_members
        slots_left = _house_slots_left(conn, structure_id, leader_id=leader_id)
        if slots_left <= 0:
            return family_members

        # One faith per hearth — match the existing head's open faith when set.
        try:
            from db import religion as _religion
            _faith = _religion.religion_of(conn, leader_id)[0]
            if not _faith:
                _faith = _religion.roll_faith(
                    _religion.county_faith(conn, structure_id), f"house|{structure_id}")
        except Exception as _exc:
            print(f"[faith] household roll failed for {structure_id}: {_exc}")
            _religion, _faith = None, None
    else:
        slots_left = None
        # One faith per hearth — the whole household worships together.
        try:
            from db import religion as _religion
            _faith = _religion.roll_faith(
                _religion.county_faith(conn, structure_id), f"house|{structure_id}")
        except Exception as _exc:
            print(f"[faith] household roll failed for {structure_id}: {_exc}")
            _religion, _faith = None, None

    def _bless(cid):
        if _faith:
            _religion.follow(conn, cid, _faith)

    # Every man of the hearth is minted with his beard, from the faith _bless
    # is about to give him (none rolled -> the secular row).
    from db.physique import SECULAR as _NO_FAITH
    _beard_faith = _faith or _NO_FAITH

    if existing_leader:
        parts = str(leader_name or "").strip().rsplit(" ", 1)
        leader_first = parts[0] if parts else ""
        surname = parts[1] if len(parts) == 2 and parts[1] else rng.choice(PEASANT_SURNAMES)
        try:
            from db import clergy_gen as _cg_names
            _used_first = _cg_names.taken_first_names(
                conn, _cg_names._county_above(conn, structure_id), leader_id
            )
        except Exception:
            _cg_names = None
            _used_first = set()
        if leader_first:
            _used_first.add(leader_first.lower())

        def _pick_first(pool):
            if _cg_names is not None:
                chosen = _cg_names.draw_first_name(rng, pool, _used_first)
            else:
                chosen = rng.choice(pool)
            _used_first.add(str(chosen).split()[0].lower())
            return chosen
    else:
        surname = rng.choice(PEASANT_SURNAMES)

        def _pick_first(pool):
            return rng.choice(pool)

        # 1. Household Leader
        leader_id = _new_cid("leader")
        leader_gender = rng.choice(["Male", "Female"])
        leader_age = rng.randint(18, 70)
        leader_dob = generate_dob(leader_age, current_date, rng=rng)
        leader_first_name = _pick_first(MALE_NAMES if leader_gender == "Male" else FEMALE_NAMES)
        leader_name = f"{leader_first_name} {surname}"

        insert_placeholder_char(conn, leader_id, leader_name, leader_dob, leader_gender,
                                religion_id=_beard_faith)
        _place_in_house(leader_id)
        _bless(leader_id)

        family_members = [{"id": leader_id, "gender": leader_gender, "age": leader_age, "role": "Leader"}]

    # 2. Spouse (90% chance if leader is >= 22)
    spouse_id = None
    if (slots_left is None or slots_left > 0) and leader_age >= 22 and (
            (head_house and leader_gender in ("Male", "Female")) or rng.random() < 0.9):
        spouse_id = _new_cid("spouse")
        spouse_gender = "Female" if leader_gender == "Male" else "Male"
        spouse_age = max(__import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN, leader_age + rng.randint(-5, 5))
        spouse_dob = generate_dob(spouse_age, current_date, rng=rng)
        spouse_first_name = _pick_first(MALE_NAMES if spouse_gender == "Male" else FEMALE_NAMES)
        spouse_name = f"{spouse_first_name} {surname}"
        
        insert_placeholder_char(conn, spouse_id, spouse_name, spouse_dob, spouse_gender,
                                religion_id=_beard_faith)
        _place_in_house(spouse_id)
        _bless(spouse_id)
        if slots_left is not None:
            slots_left -= 1

        # Link married
        conn.execute("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:MARRIED_TO]->(b)", {"id_a": leader_id, "id_b": spouse_id})
        conn.execute("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (b)-[:MARRIED_TO]->(a)", {"id_a": leader_id, "id_b": spouse_id})
        
        family_members.append({"id": spouse_id, "gender": spouse_gender, "age": spouse_age, "role": "Spouse"})
        
    # 3. Children (0 to 4)
    kid_slots = None if slots_left is None else slots_left - staff_n
    child_plan = []
    num_children = 0 if head_house else rng.randint(0, 4)
    if kid_slots is not None:
        num_children = min(num_children, max(0, kid_slots))
    # Determine mother (if any)
    mother_age = None
    if leader_gender == "Female":
        mother_age = leader_age
    elif spouse_id and spouse_gender == "Female":
        mother_age = spouse_age
        
    # Children must be at least 15 years younger than mother (if exists), or leader/spouse
    if existing_leader:
        max_parent_age = min(leader_age, spouse_age) if spouse_id else leader_age
    else:
        max_parent_age = mother_age if mother_age else (spouse_age if spouse_id else leader_age)
    max_child_age = max_parent_age - 15


    if head_house and max_child_age >= 0:
        # THE HEIR AND THE MARRYING-AGE CHILD (head's house): child 0 is the eldest, old enough
        # to marry when the head's age allows; child 1 of marrying age younger than the heir,
        # when that fits; then up to two younger children. Age arithmetic decides, never forced.
        from db.ages import ROMANCE_MIN as _RMIN
        # From RMIN+1 when two marrying-age children can fit, so the younger (RMIN..heir-1) always does.
        heir_age = rng.randint(_RMIN + 1 if max_child_age >= _RMIN + 1 else min(max_child_age, _RMIN),
                               max_child_age)
        heir_gender = rng.choice(["Male", "Female"])
        child_plan.append((heir_gender, heir_age))
        if heir_age - 1 >= _RMIN:
            child_plan.append(("Female" if heir_gender == "Male" else "Male",
                               rng.randint(_RMIN, heir_age - 1)))
        if heir_age >= 1:
            for _x in range(rng.randint(0, 2)):
                child_plan.append((rng.choice(["Male", "Female"]), rng.randint(0, heir_age - 1)))
        num_children = len(child_plan)
        if kid_slots is not None:
            num_children = min(num_children, max(0, kid_slots))

    # BF 12-02 (player: "He doesn't have a mother?"): a house with children but
    # no spouse left the children with no co-parent at all. The co-parent is
    # minted DEAD — never placed in the house, so no slot is spent — and
    # married to the leader (a widow(er)'s hearth, as the forge's 3b does).
    # Her own draws come from an id-seeded rng: the house's stream is unchanged.
    dead_coparent = None
    if spouse_id is None and max_child_age >= 0 and num_children > 0:
        dead_coparent = _new_cid("coparent")
        _drng = random.Random(zlib.crc32(f"coparent|{dead_coparent}".encode("utf-8")) & 0xFFFFFFFF)
        _cp_gender = "Female" if leader_gender == "Male" else "Male"
        _cp_age = max(__import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN,
                      leader_age + _drng.randint(-5, 5), max_child_age + 15)
        _cp_first = _drng.choice(MALE_NAMES if _cp_gender == "Male" else FEMALE_NAMES)
        insert_placeholder_char(conn, dead_coparent, f"{_cp_first} {surname}",
                                generate_dob(_cp_age, current_date, rng=_drng), _cp_gender,
                                religion_id=_beard_faith)
        _bless(dead_coparent)
        conn.execute("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:MARRIED_TO]->(b)", {"id_a": leader_id, "id_b": dead_coparent})
        conn.execute("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (b)-[:MARRIED_TO]->(a)", {"id_a": leader_id, "id_b": dead_coparent})
    _child_dobs = []

    if max_child_age >= 0:
        for i in range(num_children):
            child_id = _new_cid(f"child_{i}")
            if child_plan:
                child_gender, child_age = child_plan[i]
            else:
                child_gender = rng.choice(["Male", "Female"])
                child_age = rng.randint(0, max_child_age)
            child_dob = generate_dob(child_age, current_date, rng=rng)
            child_first_name = _pick_first(MALE_NAMES if child_gender == "Male" else FEMALE_NAMES)
            child_name = f"{child_first_name} {surname}"
            
            insert_placeholder_char(conn, child_id, child_name, child_dob, child_gender,
                                    religion_id=_beard_faith)
            _place_in_house(child_id)
            _bless(child_id)

            # Parents relations
            conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"pid": leader_id, "cid": child_id})
            conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (c)-[:IS_CHILD_OF]->(p)", {"pid": leader_id, "cid": child_id})
            
            _co = spouse_id or dead_coparent
            if _co:
                conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"pid": _co, "cid": child_id})
                conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (c)-[:IS_CHILD_OF]->(p)", {"pid": _co, "cid": child_id})
            _child_dobs.append(child_dob)
                
            family_members.append({"id": child_id, "gender": child_gender, "age": child_age, "role": "Child"})

    if dead_coparent:
        # Buried after the youngest child's birth, before today (death_engine's
        # columns: is_dead, died_on, death_cause — never NULL).
        _lo = max(_child_dobs) + datetime.timedelta(days=30) if _child_dobs else current_date
        _hi = current_date - datetime.timedelta(days=1)
        if _lo > _hi:
            _lo = _hi
        _died = _lo + datetime.timedelta(days=_drng.randint(0, (_hi - _lo).days))
        from db.population_engine import GEN_DEATH_CAUSES as _causes
        mark_dead_or_defer(conn, dead_coparent, _died, _drng.choice(_causes))

    # 4. Extended Family (0 to 4)
    _skin_extra = []  # kin minted here who never join family_members
    num_ext = 0 if existing_leader else rng.randint(0, 4)
    if num_ext > 0:
        from db.population_engine import GEN_DEATH_CAUSES as _ext_causes

        def _bury_bridge(cid, tag, child_dobs):
            _brng = random.Random(zlib.crc32(f"{tag}|{cid}".encode("utf-8")) & 0xFFFFFFFF)
            _lo = (max(child_dobs) + datetime.timedelta(days=30)) if child_dobs else current_date
            _hi = current_date - datetime.timedelta(days=1)
            if _lo > _hi:
                _lo = _hi
            _died = _lo + datetime.timedelta(days=_brng.randint(0, max(0, (_hi - _lo).days)))
            mark_dead_or_defer(conn, cid, _died, _brng.choice(_ext_causes))

        # Common grandparent/ancestor bridge connecting siblings/aunts/uncles/cousins.
        # Kept alive only if rolled as a resident Grandparent; otherwise buried so no
        # living connection node is ever left homeless without LOCATED_IN.
        ancestor_id = _new_cid("ancestor")
        _skin_extra.append(ancestor_id)
        ancestor_gender = rng.choice(["Male", "Female"])
        ancestor_age = max(18, leader_age) + rng.randint(18, 40)
        ancestor_dob = generate_dob(ancestor_age, current_date, rng=rng)
        ancestor_first_name = rng.choice(MALE_NAMES if ancestor_gender == "Male" else FEMALE_NAMES)
        ancestor_name = f"{ancestor_first_name} {surname}"
        
        insert_placeholder_char(conn, ancestor_id, ancestor_name, ancestor_dob, ancestor_gender,
                                religion_id=_beard_faith)
        _bless(ancestor_id)
        # Connect ancestor as parent of Leader
        conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"pid": ancestor_id, "cid": leader_id})
        conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (c)-[:IS_CHILD_OF]->(p)", {"pid": ancestor_id, "cid": leader_id})
        _anc_child_dobs = [leader_dob] if leader_dob else []
        
        for i in range(num_ext):
            ext_type = rng.choice(["Grandparent", "Aunt", "Uncle", "Cousin"])
            ext_id = _new_cid(f"ext_{i}")
            
            if ext_type == "Grandparent":
                # Grandparent is already represented if we use the ancestor_id!
                # But let's place this grandparent in the household.
                # So we just use the ancestor and set their location to the house.
                # ONCE: a second "Grandparent" roll is the same soul, and
                # placing him again minted a duplicate LOCATED_IN (18 villagers
                # on e-a-t, 10-03) that every occupant read counted twice.
                if any(m["id"] == ancestor_id for m in family_members):
                    continue
                conn.execute("""
                    MATCH (c:Character {id: $cid}), (s:LocationNode {id: $sid})
                    CREATE (c)-[:LOCATED_IN]->(s)
                """, {"cid": ancestor_id, "sid": structure_id})
                family_members.append({"id": ancestor_id, "gender": ancestor_gender, "age": ancestor_age, "role": "Grandparent"})
                
            elif ext_type in ["Aunt", "Uncle"]:
                ext_gender = "Female" if ext_type == "Aunt" else "Male"
                ext_age = leader_age + rng.randint(-10, 15)
                ext_age = max(16, ext_age)
                ext_dob = generate_dob(ext_age, current_date, rng=rng)
                ext_first_name = rng.choice(MALE_NAMES if ext_gender == "Male" else FEMALE_NAMES)
                ext_name = f"{ext_first_name} {surname}"
                
                insert_placeholder_char(conn, ext_id, ext_name, ext_dob, ext_gender,
                                        religion_id=_beard_faith)
                _bless(ext_id)
                conn.execute("""
                    MATCH (c:Character {id: $cid}), (s:LocationNode {id: $sid})
                    CREATE (c)-[:LOCATED_IN]->(s)
                """, {"cid": ext_id, "sid": structure_id})

                # Connect ancestor as parent of Aunt/Uncle (making them sibling of Leader's parent, i.e. Aunt/Uncle of Leader)
                conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"pid": ancestor_id, "cid": ext_id})
                conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (c)-[:IS_CHILD_OF]->(p)", {"pid": ancestor_id, "cid": ext_id})
                _anc_child_dobs.append(ext_dob)
                
                family_members.append({"id": ext_id, "gender": ext_gender, "age": ext_age, "role": ext_type})
                
            elif ext_type == "Cousin":
                # Cousin is a child of an Aunt/Uncle (dead bridge node, never left homeless)
                au_id = _new_cid(f"au_{i}")
                _skin_extra.append(au_id)
                au_gender = rng.choice(["Male", "Female"])
                au_age = leader_age + rng.randint(-5, 15)
                au_age = max(30, au_age) # old enough to have cousin child
                au_dob = generate_dob(au_age, current_date, rng=rng)
                au_first_name = rng.choice(MALE_NAMES if au_gender == "Male" else FEMALE_NAMES)
                au_name = f"{au_first_name} {surname}"
                
                insert_placeholder_char(conn, au_id, au_name, au_dob, au_gender,
                                        religion_id=_beard_faith)
                _bless(au_id)
                # Connect ancestor as parent of Aunt/Uncle
                conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"pid": ancestor_id, "cid": au_id})
                conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (c)-[:IS_CHILD_OF]->(p)", {"pid": ancestor_id, "cid": au_id})
                _anc_child_dobs.append(au_dob)
                
                # Now create the Cousin
                cousin_gender = rng.choice(["Male", "Female"])
                cousin_age = max(0, au_age - rng.randint(15, 40))
                cousin_dob = generate_dob(cousin_age, current_date, rng=rng)
                cousin_first_name = rng.choice(MALE_NAMES if cousin_gender == "Male" else FEMALE_NAMES)
                cousin_name = f"{cousin_first_name} {surname}"
                
                insert_placeholder_char(conn, ext_id, cousin_name, cousin_dob, cousin_gender,
                                        religion_id=_beard_faith)
                _bless(ext_id)
                conn.execute("""
                    MATCH (c:Character {id: $cid}), (s:LocationNode {id: $sid})
                    CREATE (c)-[:LOCATED_IN]->(s)
                """, {"cid": ext_id, "sid": structure_id})

                # Connect Aunt/Uncle as parent of Cousin and bury the unplaced bridge parent
                conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"pid": au_id, "cid": ext_id})
                conn.execute("MATCH (p:Character {id: $pid}), (c:Character {id: $cid}) CREATE (c)-[:IS_CHILD_OF]->(p)", {"pid": au_id, "cid": ext_id})
                _bury_bridge(au_id, "au", [cousin_dob])
                
                family_members.append({"id": ext_id, "gender": cousin_gender, "age": cousin_age, "role": "Cousin"})

        if not any(m["id"] == ancestor_id for m in family_members):
            _bury_bridge(ancestor_id, "ancestor", _anc_child_dobs)
                
    # THE TOWN HEAD'S STAFF: a Clerk (works at the hall by day: schedule_model) and two Servants.
    # Not kin, another surname, the hearth's faith. Reserved out of the house cap above.
    staff = []
    if staff_n:
        _room = _house_slots_left(conn, structure_id, leader_id=leader_id)
        for _slot, _role, _lo, _hi, _fem in (("clerk", "Clerk", 22, 50, False),
                                            ("servant_0", "Servant", 16, 40, True),
                                            ("servant_1", "Servant", 16, 40, False)):
            if _room <= 0:
                break
            _room -= 1
            sid_ = _new_cid(_slot)
            s_gender = ("Female" if rng.random() < 0.5 else "Male") if _slot != "servant_0" else "Female"
            if _slot == "clerk":
                s_gender = "Male" if rng.random() < 0.85 else "Female"
            s_age = rng.randint(_lo, _hi)
            s_surname = rng.choice(PEASANT_SURNAMES)
            for _try in range(8):
                if s_surname != surname:
                    break
                s_surname = rng.choice(PEASANT_SURNAMES)
            s_first = _pick_first(MALE_NAMES if s_gender == "Male" else FEMALE_NAMES)
            insert_placeholder_char(conn, sid_, f"{s_first} {s_surname}",
                                    generate_dob(s_age, current_date, rng=rng), s_gender,
                                    roles=["Resident", _role], religion_id=_beard_faith)
            _place_in_house(sid_)
            _bless(sid_)
            staff.append({"id": sid_, "gender": s_gender, "age": s_age, "role": _role})

    # THE SKIN LINE (physique.py): every soul minted above was settled as a
    # founder at insert; now the IS_PARENT_OF edges exist, the whole house is
    # settled together — children take their parents' line, the leader and
    # his aunts and uncles the common ancestor's. An existing leader's own
    # sheet is never rewritten.
    skin_targets = (
        [m["id"] for m in family_members if m["id"] != leader_id]
        if existing_leader
        else [m["id"] for m in family_members] + _skin_extra
    )
    if skin_targets:
        try:
            from db.physique import harmonise_skin_lines_db
            harmonise_skin_lines_db(conn, skin_targets)
        except Exception as exc:
            print(f"[physique] household skin lines skipped: {exc}")
    family_members.extend(staff)
    return family_members


def mint_master(conn, structure_id, role, key, current_date=None):
    """Mint ONE deterministic newcomer master soul at `structure_id` for a
    vacated industry (Phase P1b succession). Never mints a full crew.
    """
    import zlib

    def _h01(s):
        return (zlib.crc32(str(s).encode()) % 100_000) / 100_000.0

    key_s = str(key or "")
    cid = f"ch_{zlib.crc32(key_s.encode()) & 0xffffffff:08x}"
    master_role = str(role or "Keeper")

    if conn is None:
        return cid

    have = conn.execute("MATCH (c:Character {id: $cid}) RETURN c.id", {"cid": cid})
    if have.has_next():
        return cid

    if not current_date:
        res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
        current_date = res.get_next()[0] if res.has_next() else datetime.date(1066, 1, 1)
    if hasattr(current_date, "date"):
        current_date = current_date.date()
    elif not isinstance(current_date, datetime.date):
        current_date = datetime.date(1066, 1, 1)

    gender = "Male" if _h01(f"{key_s}|gender") < 0.5 else "Female"
    age = 28 + int(_h01(f"{key_s}|age") * 33)  # 28..60
    birth_year = current_date.year - age
    birth_month = 1 + int(_h01(f"{key_s}|bmonth") * 12)
    birth_day = 1 + int(_h01(f"{key_s}|bday") * 28)
    if (birth_month, birth_day) > (current_date.month, current_date.day):
        birth_year -= 1
    dob = datetime.date(birth_year, birth_month, birth_day)

    pool = MALE_NAMES if gender == "Male" else FEMALE_NAMES
    first = pool[int(_h01(f"{key_s}|first") * len(pool)) % len(pool)]
    surname = PEASANT_SURNAMES[int(_h01(f"{key_s}|surname") * len(PEASANT_SURNAMES)) % len(PEASANT_SURNAMES)]
    name = f"{first} {surname}"

    try:
        from db import religion as _religion
        _bfaith = None
        if structure_id:
            _res = conn.execute(
                "MATCH (s:LocationNode {id: $id}) RETURN s.blob",
                {"id": structure_id},
            )
            if _res.has_next():
                try:
                    _bfaith = (json.loads(_res.get_next()[0] or "{}") or {}).get("faith")
                except Exception:
                    _bfaith = None
        _state = _bfaith or (_religion.county_faith(conn, structure_id) if structure_id else "rel_catholic")
        _faith = _religion.roll_faith(_state, f"staff|{structure_id}", urban=True)
    except Exception as _exc:
        print(f"[faith] staff roll failed for {structure_id}: {_exc}")
        _religion, _faith = None, None

    from db.physique import SECULAR as _NO_FAITH
    _beard_faith = _faith or _NO_FAITH

    insert_placeholder_char(
        conn, cid, name, dob, gender,
        roles=["Resident", master_role],
        religion_id=_beard_faith,
    )
    if structure_id:
        from db import workplace as _workplace
        home_loc = structure_id
        _sr = conn.execute("MATCH (s:LocationNode {id: $sid}) RETURN s.type, s.name, s.blob", {"sid": structure_id})
        if _sr.has_next():
            _st, _sn, _sb = _sr.get_next()
            if _st == "Structure":
                _sub = str((_workplace._blob(_sb)).get("charter_subcategory") or _sn or "")
                if _sub in _workplace.COMMUTER_SUBCATS and not _is_wild_landmark(conn, structure_id):
                    _pr = conn.execute(
                        "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $sid}) "
                        "WHERE p.type IN ['Settlement', 'Village', 'Hamlet'] RETURN p.id ORDER BY p.id LIMIT 1",
                        {"sid": structure_id},
                    )
                    if _pr.has_next():
                        _hid, _ = _workplace.pick_residential_house(conn, str(_pr.get_next()[0]), seed_key=key_s)
                        if _hid:
                            home_loc = _hid
                _workplace.set_workplace(conn, cid, structure_id, role=master_role)
        conn.execute(
            "MATCH (c:Character {id: $cid}), (s:LocationNode {id: $sid}) CREATE (c)-[:LOCATED_IN]->(s)",
            {"cid": cid, "sid": home_loc},
        )
        conn.execute("MATCH (c:Character {id: $cid}) SET c.home_id = $hid", {"cid": cid, "hid": str(home_loc)})
        if home_loc != structure_id:
            try:
                from db.sleep_assign import ensure_sleep_assignments
                ensure_sleep_assignments(conn, home_loc)
            except Exception:
                pass
    if _faith:
        try:
            _religion.follow(conn, cid, _faith)
        except Exception as _exc:
            print(f"[faith] follow failed for {cid}: {_exc}")
    return cid
