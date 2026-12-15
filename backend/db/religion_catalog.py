"""
religion_catalog.py — the faiths of 1066. Single source of truth.

Every doctrine, clergy title, building name, holy day and tolerance rule for
every religion lives HERE, in code, keyed by a stable religion id. The
per-world ReligionNode rows are thin anchors for FOLLOWS_RELIGION /
SECRETLY_FOLLOWS / STATE_RELIGION edges; they carry only the legacy five
columns and are NEVER the source of doctrine. That is deliberate: node rows
are frozen per-world copies, so any doctrine stored in them could never be
balance-patched. Catalog-in-code reaches every world instantly.

Rules of the module:
  - Pure data + pure functions. No kuzu, no conn, no I/O. Conn-touching
    helpers live in religion.py.
  - Ids are forever. Renames happen in "name"; ids never change. Legacy ids
    map through ALIASES (old worlds keep their edges byte-for-byte).
  - Trait names in piety_traits MUST exist in traits.json.
  - Weekday ints are Python date.weekday(): 0=Monday .. 6=Sunday.

Doctrine key contract (consumed by religion_mechanics / matchmaking /
death_engine / religion_calendar — keep the vocabularies stable):
  marriage_type          'monogamy' | 'polygyny_4' | 'polygyny_unlimited'
  concubine_cap          int, 0 = concubinage forbidden
  divorce                'none' | 'clergy_annulment' | 'male_repudiation'
                         | 'mutual_get' | 'easy'
  concubine_born_inherit bool
  succession_law         free string written to TitleNode.succession_law
  child_faith            'father' | 'mother'
  cousin_marriage        bool
  matrilocal             bool (groom relocates on marriage)
  blot                   bool (animal sacrifice rite exists)
  human_sacrifice        bool
  mourning_days          int (remarriage cooldown for widows)
  sin_templates          list of drama template keys that cost piety on exposure
  female_rulers          'no' | 'grudging' | 'yes' | 'required'
  conversion_stance      'proselytizing' | 'closed'
"""
import zlib

# ---------------------------------------------------------------------------
# aliases — old worlds resolve through here; never rewrite their edges
# ---------------------------------------------------------------------------

ALIASES = {
    "rel_pagan": "rel_norse",   # "Old Paganism" worlds become Norse in doctrine
}

# tolerance ladder: 4 same faith · 3 astray (same group) · 2 tolerated ·
# 1 hostile · 0 anathema
TOL_SAME, TOL_ASTRAY, TOL_TOLERATED, TOL_HOSTILE, TOL_ANATHEMA = 4, 3, 2, 1, 0

# directional overrides for history's sharp edges; default comes from groups
_TOLERANCE_OVERRIDES = {
    ("rel_catholic", "rel_cathar"): TOL_ANATHEMA,
    ("rel_orthodox", "rel_cathar"): TOL_ANATHEMA,
    ("rel_cathar", "rel_catholic"): TOL_HOSTILE,   # they pity the corrupted church
    ("rel_cathar", "rel_orthodox"): TOL_HOSTILE,
    ("rel_sunni", "rel_catholic"): TOL_TOLERATED,  # dhimmi — People of the Book
    ("rel_sunni", "rel_orthodox"): TOL_TOLERATED,
    ("rel_sunni", "rel_jewish"): TOL_TOLERATED,
    ("rel_catholic", "rel_jewish"): TOL_TOLERATED,  # protected, disdained
    ("rel_orthodox", "rel_jewish"): TOL_TOLERATED,
}

_GROUP_OF_GROUP = {
    # same group -> astray; different group -> hostile, unless tolerated below
    ("christian", "abrahamic"): TOL_TOLERATED,
    ("abrahamic", "christian"): TOL_TOLERATED,
}

_DEFAULT_SERVICE_HOUR = 9

# ---------------------------------------------------------------------------
# the catalog
# ---------------------------------------------------------------------------

CATALOG = {
    # =======================================================================
    "rel_catholic": {
        "name": "Catholicism",
        "adjective": "Catholic",
        "group": "christian",
        "legacy": False, "secret_only": False,
        "flavor": ("God the Father, Son and Holy Ghost; the Latin Vulgate; "
                   "saints and relics; Rome holds the keys of Peter"),
        "head_of_faith": "Pope Alexander II",
        "holy_city_flavor": "Rome",
        "fervor": 55,
        "clergy": {
            "shrine": "Shrine Keeper", "parish": "Priest", "prelate": "Bishop",
            "monastic": "Abbot", "court": "Chaplain",
            "restriction": "male", "celibate": True, "can_marry": False,
            "monk": "Monk", "nun": "Nun",
        },
        "buildings": {"Shrine": "Wayside Shrine", "Chapel": "Chapel",
                      "Church": "Parish Church", "Monastery": "Monastery",
                      "Cathedral": "Cathedral"},
        "dedications": ["St. Peter", "St. Jude", "St. Edmund", "St. Cuthbert",
                        "St. Margaret", "Our Lady"],
        "castle_chapel": "Castle Chapel",
        "motif": "spire",
        "holy_days": {
            "weekly_day": 6, "service_hour": 9,
            "rest": "full",   # no labour all day (db/holy_day.py); other faiths keep the office hour only
            "festivals": [
                {"key": "christmas", "name": "Christmas", "month": 12, "day": 25, "tier": "major"},
                {"key": "easter", "name": "Eastertide", "month": 4, "day": 16, "tier": "major"},
                {"key": "michaelmas", "name": "Michaelmas", "month": 9, "day": 29, "tier": "minor"},
                {"key": "all_saints", "name": "All Saints", "month": 11, "day": 1, "tier": "minor"},
            ],
        },
        "funeral_rite": "burial",
        "doctrine": {
            "marriage_type": "monogamy", "concubine_cap": 0,
            "divorce": "clergy_annulment", "concubine_born_inherit": False,
            "succession_law": "Agnatic-Cognatic Primogeniture",
            "child_faith": "father", "cousin_marriage": False,
            "matrilocal": False, "blot": False, "human_sacrifice": False,
            "mourning_days": 270, "female_rulers": "grudging",
            "conversion_stance": "proselytizing",
            "sin_templates": ["tryst", "affair", "secret_rite"],
            "special": ["clerical_celibacy"],
        },
        "piety_traits": {"Chaste": 10, "Zealous": 10, "Temperate": 5, "Humble": 5,
                         "Forgiving": 5, "Compassionate": 5,
                         "Lustful": -10, "Adulterer": -15, "Against Nature": -15,
                         "Witch": -20, "Cynical": -10, "Deviant": -10, "Kinslayer": -20},
        "acting_directive": ("You live under the eye of Mother Church: sin is real, "
                             "confession washes it, and Rome's word outranks any king's."),
        "summary": ["One wife, no divorce — annulment by the Church alone",
                    "Celibate male clergy under Rome",
                    "Sons inherit before daughters"],
        "moral_code": {
            "permitted": "One lawful wife, agnatic-cognatic inheritance, war in God's name, male clergy.",
            "not_sins": "Wealth accumulation for lords or Church, martial violence in defense or holy war.",
            "sins": "Adultery, trysts, concubinage, divorce (annulment by Rome only), cousin marriage, sodomy, witchcraft/heresy, kinslaying, clerical marriage.",
            "virtues": "Chastity, zeal, temperance, humility, forgiveness, compassion, obedience to Holy Mother Church.",
        },
    },
    # =======================================================================
    "rel_orthodox": {
        "name": "Orthodoxy",
        "adjective": "Orthodox",
        "group": "christian",
        "legacy": False, "secret_only": False,
        "flavor": ("The Holy Trinity rightly worshipped; icons and incense; "
                   "Constantinople, the God-guarded city. Rome fell into error "
                   "twelve years past"),
        "head_of_faith": "the Ecumenical Patriarch of Constantinople",
        "holy_city_flavor": "Constantinople",
        "fervor": 55,
        "clergy": {
            "shrine": "Shrine Keeper", "parish": "Priest", "prelate": "Metropolitan",
            "monastic": "Hegumen", "court": "Court Priest",
            "restriction": "male", "celibate": "monastic", "can_marry": True,
            "monk": "Monk", "nun": "Nun",
        },
        "buildings": {"Shrine": "Icon Shrine", "Chapel": "Chapel",
                      "Church": "Orthodox Church", "Monastery": "Monastery",
                      "Cathedral": "Great Cathedral"},
        "dedications": ["St. Basil", "St. Nicholas", "St. Demetrios",
                        "Hagia Sophia", "the Theotokos"],
        "castle_chapel": "Icon Chapel",
        "motif": "dome",
        "holy_days": {
            "weekly_day": 6, "service_hour": 9,
            "rest": "full",   # no labour all day (db/holy_day.py); other faiths keep the office hour only
            "festivals": [
                {"key": "pascha", "name": "Pascha", "month": 4, "day": 16, "tier": "major"},
                {"key": "nativity", "name": "the Nativity", "month": 12, "day": 25, "tier": "major"},
                {"key": "theophany", "name": "Theophany", "month": 1, "day": 6, "tier": "minor"},
                {"key": "dormition", "name": "the Dormition", "month": 8, "day": 15, "tier": "minor"},
            ],
        },
        "funeral_rite": "burial",
        "doctrine": {
            "marriage_type": "monogamy", "concubine_cap": 0,
            "divorce": "mutual_get", "concubine_born_inherit": False,
            "succession_law": "Agnatic-Cognatic Primogeniture",
            "child_faith": "father", "cousin_marriage": False,
            "matrilocal": False, "blot": False, "human_sacrifice": False,
            "mourning_days": 270, "female_rulers": "yes",
            "conversion_stance": "proselytizing",
            "sin_templates": ["tryst", "affair", "secret_rite"],
            "special": ["caesaropapism"],
        },
        "piety_traits": {"Zealous": 10, "Humble": 10, "Temperate": 5, "Patient": 5,
                         "Compassionate": 5,
                         "Lustful": -8, "Adulterer": -12, "Witch": -15,
                         "Cynical": -10, "Heretic": -15},
        "acting_directive": ("You keep the true rite as Constantinople keeps it: "
                             "solemn, unhurried, sure that the Latins have strayed."),
        "summary": ["One wife; divorce rare but lawful (Byzantine law)",
                    "Parish priests marry; bishops are monks",
                    "Empresses have reigned — women may rule"],
        "moral_code": {
            "permitted": "One lawful wife, divorce by mutual consent/church writ, female rulers, married parish priests.",
            "not_sins": "Divorce under lawful church decree, female rulers, parish priests taking wives.",
            "sins": "Adultery, trysts, concubinage without marriage, heresy, disrespecting icons, cynically mocking holy rites.",
            "virtues": "Zeal, humility, temperance, patience, compassion, honoring the holy icons and rites.",
        },
    },
    # =======================================================================
    "rel_sunni": {
        "name": "Sunni Islam",
        "adjective": "Muslim",
        "group": "abrahamic",
        "legacy": False, "secret_only": False,
        "flavor": ("There is no god but Allah and Muhammad is His Messenger; "
                   "the Qur'an recited; the Five Pillars; the Abbasid Caliph "
                   "in Baghdad"),
        "head_of_faith": "the Caliph in Baghdad",
        "holy_city_flavor": "Mecca",
        "fervor": 60,
        "clergy": {
            "shrine": "Muezzin", "parish": "Imam", "prelate": "Grand Mufti",
            "monastic": "Madrasa Master", "court": "Court Imam",
            "restriction": "male", "celibate": False, "can_marry": True,
            "monk": "Dervish", "nun": None,
        },
        "buildings": {"Shrine": "Musalla", "Chapel": "Masjid",
                      "Church": "Mosque", "Monastery": "Madrasa",
                      "Cathedral": "Great Mosque"},
        "dedications": [],
        "castle_chapel": "Castle Masjid",
        "motif": "minaret",
        "holy_days": {
            "weekly_day": 4, "service_hour": 12,
            "festivals": [
                {"key": "eid_fitr", "name": "Eid al-Fitr", "month": 5, "day": 20, "tier": "major"},
                {"key": "eid_adha", "name": "Eid al-Adha", "month": 7, "day": 27, "tier": "major"},
                {"key": "ashura", "name": "Ashura", "month": 2, "day": 8, "tier": "minor"},
            ],
        },
        "funeral_rite": "burial",
        "doctrine": {
            "marriage_type": "polygyny_4", "concubine_cap": 4,
            "divorce": "male_repudiation", "concubine_born_inherit": True,
            "succession_law": "Agnatic Primogeniture (concubine-born inherit)",
            "child_faith": "father", "cousin_marriage": True,
            "matrilocal": False, "blot": False, "human_sacrifice": False,
            "mourning_days": 130, "female_rulers": "no",
            "conversion_stance": "proselytizing",
            "sin_templates": ["tryst", "affair", "secret_rite"],
            "special": ["no_alcohol", "dhimmi_tolerance", "qurbani"],
        },
        "piety_traits": {"Temperate": 10, "Generous": 10, "Just": 8, "Humble": 5,
                         "Diligent": 5, "Zealous": 8,
                         "Drunkard": -20, "Greedy": -10, "Lustful": -5,
                         "Adulterer": -15, "Cynical": -10},
        "acting_directive": ("You submit to Allah in all things: prayer marks your "
                             "hours, wine never passes your lips, and generosity "
                             "to the poor is a debt, not a gift."),
        "summary": ["Up to four wives, and concubines besides",
                    "Divorce at the husband's word (talaq)",
                    "Concubine-born sons inherit; wine is forbidden"],
        "moral_code": {
            "permitted": "Up to four wives, concubines, divorce at husband's declaration (talaq), cousin marriage, concubine-born sons inheriting equally.",
            "not_sins": "Polygyny (up to 4 wives), concubinage, divorce, and wealth from lawful trade are natural and lawful — halal, not forbidden.",
            "sins": "Drinking alcohol (wine/beer strictly forbidden), adultery outside marriage or concubinage, greed, arrogance, apostasy, cynical mockery of the Qur'an.",
            "virtues": "Temperance, charity/generosity to the poor (zakat), justice, diligence in prayer.",
        },
    },
    # =======================================================================
    "rel_jewish": {
        "name": "Judaism",
        "adjective": "Jewish",
        "group": "abrahamic",
        "legacy": False, "secret_only": False,
        "flavor": ("HaShem, God of Abraham; the Torah and Talmud; the Law kept "
                   "in exile among the nations"),
        "head_of_faith": "the Exilarch in Babylon",
        "holy_city_flavor": "Jerusalem",
        "fervor": 45,
        "clergy": {
            "shrine": "Shammash", "parish": "Rabbi", "prelate": "Chief Rabbi",
            "monastic": "Rosh Yeshiva", "court": "Court Rabbi",
            "restriction": "male", "celibate": False, "can_marry": True,
            "monk": "Scholar", "nun": None,
        },
        "buildings": {"Shrine": "Mikveh", "Chapel": "Beth Midrash",
                      "Church": "Synagogue", "Monastery": "Yeshiva",
                      "Cathedral": "Great Synagogue"},
        "dedications": [],
        "castle_chapel": "Court Beth Midrash",
        "motif": "none",   # deliberately low-profile, diaspora habit
        "holy_days": {
            "weekly_day": 5, "service_hour": 9,
            "rest": "full",   # no labour all day (db/holy_day.py); other faiths keep the office hour only
            "festivals": [
                {"key": "passover", "name": "Passover", "month": 4, "day": 11, "tier": "major"},
                {"key": "rosh_hashanah", "name": "Rosh Hashanah", "month": 9, "day": 14, "tier": "major"},
                {"key": "yom_kippur", "name": "Yom Kippur", "month": 9, "day": 23, "tier": "major"},
                {"key": "hanukkah", "name": "Hanukkah", "month": 12, "day": 8, "tier": "minor"},
            ],
        },
        "funeral_rite": "burial",
        "doctrine": {
            "marriage_type": "monogamy", "concubine_cap": 0,
            "divorce": "mutual_get", "concubine_born_inherit": False,
            "succession_law": "Agnatic-Cognatic Primogeniture",
            "child_faith": "mother",   # matrilineal — the one mother-line faith
            "cousin_marriage": True,
            "matrilocal": False, "blot": False, "human_sacrifice": False,
            "mourning_days": 90, "female_rulers": "no",
            "conversion_stance": "closed",
            "sin_templates": ["tryst", "affair"],
            "special": ["diaspora", "sabbath_rest"],
        },
        "piety_traits": {"Diligent": 10, "Just": 10, "Honest": 8, "Temperate": 5,
                         "Patient": 5,
                         "Deceitful": -10, "Adulterer": -12, "Cynical": -8,
                         "Drunkard": -3},
        "acting_directive": ("You keep the Law in a land not your own: study is "
                             "worship, the Sabbath is kept whatever lords demand, "
                             "and caution around the mighty is a survival skill."),
        "summary": ["One wife; divorce by mutual writ (the get)",
                    "Faith passes through the mother",
                    "A people apart — no converts sought, no homeland held"],
        "moral_code": {
            "permitted": "One lawful wife, divorce by mutual writ (the get), cousin marriage, matrilineal descent of faith.",
            "not_sins": "Lawful divorce by writ of get, wealth acquired through honest trade or study.",
            "sins": "Deceit, adultery, cynical mockery of the Torah, breaking the Sabbath, dishonoring kin.",
            "virtues": "Diligence in study, justice, honesty, temperance, patience, keeping the Law in exile.",
        },
    },
    # =======================================================================
    "rel_norse": {
        "name": "Norse Paganism",
        "adjective": "Norse",
        "group": "pagan",
        "legacy": False, "secret_only": False,
        "flavor": ("Odin All-Father, red-bearded Thor, Freyja of the Vanir; "
                   "no book — runes, oaths and the blót; the great temple at "
                   "Uppsala"),
        "head_of_faith": "the High Godi of Uppsala",
        "holy_city_flavor": "Uppsala",
        "fervor": 70,
        "clergy": {
            "shrine": "Vé-Keeper", "parish": "Godi", "prelate": "High Godi",
            "monastic": "Blót-Master", "court": "Court Godi",
            "restriction": "none", "celibate": False, "can_marry": True,
            "monk": None, "nun": "Gydja",
        },
        "buildings": {"Shrine": "Vé", "Chapel": "Hörgr",
                      "Church": "Hof", "Monastery": "Blót Hall",
                      "Cathedral": "Great Temple"},
        "dedications": ["Odin", "Thor", "Freyja", "Tyr"],
        "castle_chapel": "Hof Shrine",
        "motif": "poles",
        "holy_days": {
            "weekly_day": 3, "service_hour": 17,   # Thor's day, evening rite
            "festivals": [
                {"key": "yule", "name": "Yule", "month": 12, "day": 21, "tier": "major"},
                {"key": "sigrblot", "name": "Sigrblót", "month": 4, "day": 20, "tier": "major"},
                {"key": "midsumar", "name": "Miðsumar", "month": 6, "day": 21, "tier": "minor"},
                {"key": "winter_nights", "name": "Winter Nights", "month": 10, "day": 14, "tier": "major"},
            ],
        },
        "funeral_rite": "pyre",
        "doctrine": {
            "marriage_type": "monogamy", "concubine_cap": 3,
            "divorce": "easy", "concubine_born_inherit": True,
            "succession_law": "Agnatic-Cognatic Primogeniture (concubine-born inherit)",
            "child_faith": "father", "cousin_marriage": True,
            "matrilocal": False, "blot": True, "human_sacrifice": True,
            "mourning_days": 90, "female_rulers": "yes",
            "conversion_stance": "closed",
            "sin_templates": ["secret_rite"],   # oath-breaking is the sin, not lust
            "special": ["blood_feud_honor", "frilla"],
        },
        "piety_traits": {"Brave": 15, "Generous": 10, "Loyal": 8, "Vengeful": 5,
                         "Stubborn": 3,
                         "Craven": -20, "Deceitful": -15, "Traitor": -20},
        # bug inbox 20261130-005655 (user: "There is no sin in Norse
        # Paganism"): this named "sin-talk" to dismiss it, and a Norse
        # chancellor then spoke of "the sin" at every turn. Honour and shame
        # are the measure, said in their own words.
        "acting_directive": ("You hold to the old gods: a person is measured "
                             "by courage, kept oaths and the good name they "
                             "leave, and a wrong is a shame to the doer and "
                             "their kin; the blót feeds the powers that "
                             "watch."),
        "summary": ["Concubines (the frilla) beside your wife",
                    "Divorce declared before witnesses",
                    "Human sacrifice at the great blóts",
                    "Priestesses as well as priests"],
        "moral_code": {
            "permitted": "Monogamous wife, concubines (frilla), divorce declared before witnesses, cousin marriage, ritual human & animal sacrifice (blót), female priestesses (gyðja).",
            "not_sins": "Lust, concubinage (frilla), easy divorce, blood feuds, and ritual human sacrifice are natural and honorable — no shame in them.",
            "sins": "Oath-breaking, cowardice (Craven), betrayal of kin or sworn lord, deceitfulness.",
            "virtues": "Bravery, kept oaths, vengeance for slights, generosity to guests and house-carls.",
        },
    },
    # =======================================================================
    "rel_tengri": {
        "name": "Tengrism",
        "adjective": "Tengrist",
        "group": "pagan",
        "legacy": False, "secret_only": False,
        "flavor": ("Tengri, the Eternal Blue Sky, and Umay the earth-mother; "
                   "omens read in bones and wind; the kam's drum carries "
                   "prayers upward"),
        "head_of_faith": "the Great Kam of the Khagan",
        "holy_city_flavor": "the sacred mountain Ötüken",
        "fervor": 50,
        "clergy": {
            "shrine": "Ovoo Keeper", "parish": "Kam", "prelate": "Great Kam",
            "monastic": "Elder Kam", "court": "Court Kam",
            "restriction": "none", "celibate": False, "can_marry": True,
            "monk": None, "nun": "Udagan",
        },
        "buildings": {"Shrine": "Ovoo", "Chapel": "Spirit Tent",
                      "Church": "Sky Shrine", "Monastery": "Ancestor Lodge",
                      "Cathedral": "Great Ovoo"},
        "dedications": [],
        "castle_chapel": "Sky Alcove",
        "motif": "poles",
        "holy_days": {
            "weekly_day": None, "service_hour": 10,
            "festivals": [
                {"key": "spring_blessing", "name": "the Spring Horse Blessing",
                 "month": 3, "day": 21, "tier": "major"},
                {"key": "sky_offering", "name": "the Autumn Sky Offering",
                 "month": 9, "day": 22, "tier": "major"},
            ],
        },
        "funeral_rite": "sky_burial",
        "doctrine": {
            "marriage_type": "polygyny_unlimited", "concubine_cap": 4,
            "divorce": "easy", "concubine_born_inherit": True,
            "succession_law": "Agnatic Primogeniture (concubine-born inherit)",
            "child_faith": "father", "cousin_marriage": False,
            "matrilocal": False, "blot": True, "human_sacrifice": False,
            "mourning_days": 90, "female_rulers": "yes",
            "conversion_stance": "closed",
            "sin_templates": [],
            "special": ["sky_omens", "universal_tolerance", "horse_sacrifice"],
        },
        "piety_traits": {"Honest": 12, "Brave": 8, "Loyal": 8, "Ambitious": 5,
                         "Deceitful": -15, "Cynical": -10, "Craven": -8},
        "acting_directive": ("You answer to the Eternal Sky alone: a sworn oath is "
                             "iron, omens are read before deeds, and every faith "
                             "under the Sky is left to its own gods."),
        "summary": ["Wives without number, as the herds allow",
                    "Khatuns rule when the khan is away — women lead",
                    "Horse sacrifice under the open sky",
                    "Every faith tolerated beneath the Sky"],
        "moral_code": {
            "permitted": "Wives without limit (as herds allow), concubines, easy divorce, horse sacrifice, female leadership (Khatuns ruling in khan's absence), universal tolerance of other faiths.",
            "not_sins": "Polygyny, concubinage, divorce, and practicing other faiths under the Sky are natural — no offence to the Sky.",
            "sins": "Oath-breaking, deceitfulness, cowardice (Craven), mocking sky omens.",
            "virtues": "Honesty, bravery, loyalty, ambition, honoring sworn iron oaths.",
        },
    },
    # =======================================================================
    "rel_cathar": {
        "name": "Bogomilism",
        "adjective": "Bogomil",
        "group": "christian",
        "legacy": False, "secret_only": False,
        "heretical_in": ["rel_catholic", "rel_orthodox"],
        "flavor": ("The God of Light against the Demiurge who forged this world "
                   "of matter; the Gospel of John; the consolation of the "
                   "Perfect"),
        "head_of_faith": "the Grand Perfect, whereabouts hidden",
        "holy_city_flavor": "the hidden conclave",
        "fervor": 85,
        "clergy": {
            "shrine": "Elder", "parish": "Elder", "prelate": "Grand Perfect",
            "monastic": "Perfect", "court": "Perfect",
            "restriction": "none", "celibate": True, "can_marry": False,
            "monk": "Perfect", "nun": "Perfecta",
        },
        "buildings": {"Shrine": "Hidden Shrine", "Chapel": "Meeting House",
                      "Church": "Gathering Hall", "Monastery": "Hospice of the Perfect",
                      "Cathedral": "Great Gathering Hall"},
        "dedications": [],
        "castle_chapel": "Quiet Room",
        "motif": "none",   # a hidden faith builds nothing that draws the eye
        "holy_days": {
            "weekly_day": 6, "service_hour": 20,   # after dark, doors shut
            "festivals": [
                {"key": "consolation", "name": "the Feast of the Consolation",
                 "month": 4, "day": 1, "tier": "major"},
                {"key": "fast_of_light", "name": "the Fast of the Light",
                 "month": 3, "day": 1, "tier": "minor"},
            ],
        },
        "funeral_rite": "burial",
        "doctrine": {
            "marriage_type": "monogamy", "concubine_cap": 0,
            "divorce": "mutual_get", "concubine_born_inherit": False,
            "succession_law": "Cognatic Primogeniture",
            "child_faith": "father", "cousin_marriage": False,
            "matrilocal": False, "blot": False, "human_sacrifice": False,
            "mourning_days": 90, "female_rulers": "yes",
            "conversion_stance": "proselytizing",
            "sin_templates": ["tryst", "affair"],
            "special": ["pacifist_clergy", "ascetic", "commonly_secret"],
        },
        "piety_traits": {"Temperate": 12, "Chaste": 12, "Humble": 10,
                         "Compassionate": 8, "Content": 5,
                         "Greedy": -12, "Wrathful": -12, "Drunkard": -10,
                         "Callous": -8, "Lustful": -8},
        "acting_directive": ("You know this world of matter for the Demiurge's "
                             "prison: you speak of the Light carefully, for the "
                             "great churches burn those who carry it."),
        "summary": ["Women preach and inherit alike — eldest child rules",
                    "Marriage is no sacrament; parting is lawful",
                    "Anathema to Rome and Constantinople — worship in secret"],
        "moral_code": {
            "permitted": "Eldest child inheritance (cognatic), female rulers & Perfecta priestesses, mutual parting/divorce, secret worship.",
            "not_sins": "Female leadership and parting from a marriage are natural — marriage is no holy sacrament.",
            "sins": "Greed, wrath, drunkenness, callousness, lust, bloodshed, serving the corrupt material world.",
            "virtues": "Temperance, chastity, humility, compassion, content living in the Light.",
        },
    },
    # =======================================================================
    "rel_slavic": {
        "name": "Slavic Paganism",
        "adjective": "Slavic",
        "group": "pagan",
        "legacy": False, "secret_only": False,
        "flavor": ("Perun the Thunderer, Veles of the deep, Mokosh who spins "
                   "fate; carved idols under open sky; the four-faced god at "
                   "Arkona"),
        "head_of_faith": "the High Priest of Arkona",
        "holy_city_flavor": "Arkona",
        "fervor": 65,
        "clergy": {
            "shrine": "Chur Warden", "parish": "Volkhv", "prelate": "High Volkhv",
            "monastic": "Grove Keeper", "court": "Court Volkhv",
            "restriction": "none", "celibate": False, "can_marry": True,
            "monk": None, "nun": "Mokosh Priestess",
        },
        "buildings": {"Shrine": "Chur Post", "Chapel": "Kapishche",
                      "Church": "Temple of the Gods", "Monastery": "Sacred Grove Lodge",
                      "Cathedral": "Great Temple of Svantevit"},
        "dedications": ["Perun", "Veles", "Mokosh", "Svantevit"],
        "castle_chapel": "Idol Alcove",
        "motif": "poles",
        "holy_days": {
            "weekly_day": 3, "service_hour": 17,   # Perun's day
            "festivals": [
                {"key": "koliada", "name": "Koliada", "month": 12, "day": 21, "tier": "major"},
                {"key": "maslenitsa", "name": "Maslenitsa", "month": 3, "day": 1, "tier": "minor"},
                {"key": "kupala", "name": "Kupala Night", "month": 6, "day": 23, "tier": "major"},
                {"key": "dozhinki", "name": "Dozhinki", "month": 8, "day": 15, "tier": "minor"},
            ],
        },
        "funeral_rite": "pyre",
        "doctrine": {
            "marriage_type": "polygyny_4", "concubine_cap": 3,
            "divorce": "easy", "concubine_born_inherit": True,
            "succession_law": "Agnatic-Cognatic Primogeniture (concubine-born inherit)",
            "child_faith": "father", "cousin_marriage": True,
            "matrilocal": False, "blot": True, "human_sacrifice": True,
            "mourning_days": 90, "female_rulers": "yes",
            "conversion_stance": "closed",
            "sin_templates": ["secret_rite"],
            "special": ["sacred_hospitality"],
        },
        "piety_traits": {"Brave": 10, "Generous": 12, "Gregarious": 5, "Loyal": 8,
                         "Deceitful": -12, "Craven": -10, "Greedy": -8},
        "acting_directive": ("You keep faith with the old gods of thunder, herd and "
                             "hearth: a guest at your fire is sacred, and the gods "
                             "take their share of every harvest."),
        "summary": ["Several wives, and concubines besides",
                    "Divorce freely declared",
                    "The gods take offerings — rarely, a life (Perun's lots)",
                    "Priestesses of Mokosh serve beside the volkhvy"],
        "moral_code": {
            "permitted": "Multiple wives (up to 4), concubines, divorce freely declared, cousin marriage, ritual animal & human sacrifice (blót), female rulers & priestesses.",
            "not_sins": "Polygyny, concubinage, divorce, and ritual blood sacrifice are natural and honorable — no shame in them.",
            "sins": "Violating sacred hospitality (harming a guest under your roof), deceitfulness, oath-breaking, cowardice (Craven), hoarding wealth from kin/gods.",
            "virtues": "Bravery, open generosity, steadfast loyalty to hearth & kin.",
        },
    },
    # =======================================================================
    # Sisters of the Moon: LIVE again (marriage-under-strain P6, 2026-11-02) -
    # offered by the wizard, painted in small pockets (religion_geography),
    # never a homeland. Atheism below is secret by default, no longer legacy.
    # =======================================================================
    "rel_matriarchal": {
        "name": "Sisters of the Moon",
        "adjective": "Lunar",
        "group": "pagan",
        "legacy": False, "secret_only": False,
        "flavor": ("The Moon-Mother who waxes and wanes; her daughters keep the "
                   "mysteries and the men keep the fields"),
        "head_of_faith": "the Eldest Sister",
        "holy_city_flavor": "the Moon Spring",
        "fervor": 60,
        "clergy": {
            "shrine": "Moon Keeper", "parish": "Priestess", "prelate": "High Priestess",
            "monastic": "Elder Sister", "court": "High Priestess",
            "restriction": "female", "celibate": False, "can_marry": True,
            "monk": None, "nun": "Sister",
        },
        "buildings": {"Shrine": "Moon Shrine", "Chapel": "Moon Chapel",
                      "Church": "Moon Temple", "Monastery": "Sisterhouse",
                      "Cathedral": "Great Moon Temple"},
        # The Moon-Mother's three faces (P6 lore, Opus). Distinct names, never a
        # bare common word: they feed the secrets-scrubbing vocabulary.
        "dedications": ["the Moon-Mother", "the Silver Maiden", "the Waning Crone"],
        "castle_chapel": "Moon Chapel",
        "motif": "none",
        "holy_days": {
            "weekly_day": 0, "service_hour": 21,   # Monday — the Moon's day, at night
            "festivals": [
                {"key": "maiden_wake", "name": "the Maiden's Waking", "month": 2, "day": 2, "tier": "minor"},
                {"key": "full_wax", "name": "the Great Waxing", "month": 6, "day": 13, "tier": "major"},
                {"key": "harvest_moon", "name": "the Harvest Moon", "month": 9, "day": 18, "tier": "major"},
                {"key": "crone_dark", "name": "the Crone's Dark", "month": 12, "day": 20, "tier": "minor"},
            ],
        },
        "funeral_rite": "burial",
        "doctrine": {
            "marriage_type": "monogamy", "concubine_cap": 0,
            "divorce": "easy", "concubine_born_inherit": False,   # user D5 (11-02): was mutual_get
            "succession_law": "Enatic Primogeniture",
            "child_faith": "mother", "cousin_marriage": False,
            "matrilocal": True, "blot": False, "human_sacrifice": False,
            "mourning_days": 90, "female_rulers": "required",
            "conversion_stance": "closed",
            "sin_templates": ["tryst", "affair"],
            "special": [],
            # SAME-SEX LOVE IS NO SCANDAL HERE (user, 2026-11-04: "not a crime,
            # just a deed"; Sisters of the Moon only, no other faith). Read
            # through against_nature_exempt() and nowhere else.
            "same_sex_love": True,
        },
        "piety_traits": {"Patient": 8, "Compassionate": 8, "Trusting": 5,
                         "Humble": 5, "Just": 5,
                         "Arrogant": -8, "Wrathful": -8, "Deceitful": -5},
        "acting_directive": ("You serve the Moon-Mother: daughters carry the line, "
                             "the Sisters carry the mysteries, and men are loved "
                             "but not obeyed."),
        "summary": ["Daughters inherit before sons — always",
                    "Female clergy alone", "Husbands join the wife's house",
                    "Either spouse may end a marriage"],
        "moral_code": {
            "permitted": "Enatic succession (daughters rule and inherit), female clergy, matrilocal marriage (husbands join wife's house), easy divorce.",
            "not_sins": "Women ruling, female leadership, and easy divorce are natural law.",
            "sins": "Male arrogance, wrath, disobedience to the Eldest Sister, cruelty.",
            "virtues": "Patience, compassion, trusting kin, honoring the Moon-Mother.",
        },
    },
    "rel_atheism": {
        "name": "Atheism",
        "adjective": "unbelieving",
        "group": "none",
        # secret_only = never SEEDED openly and never a conversion target by
        # clergy; NOT legacy any more (P6): a soul may declare it (religion_mechanics
        # .declare_faith), a realm may hold it as its state faith.
        "legacy": False, "secret_only": True,
        "flavor": "believes in nothing above the sky",
        "head_of_faith": None,
        "holy_city_flavor": None,
        "fervor": 0,
        "clergy": {
            "shrine": None, "parish": "Philosopher", "prelate": "Philosopher",
            "monastic": "Philosopher", "court": "Philosopher",
            "restriction": "none", "celibate": False, "can_marry": True,
            "monk": None, "nun": None,
        },
        "buildings": {},
        "dedications": [],
        "castle_chapel": None,
        "motif": "none",
        "holy_days": {"weekly_day": None, "service_hour": None, "festivals": []},
        "funeral_rite": "burial",
        "doctrine": {
            "marriage_type": "monogamy", "concubine_cap": 0,
            "divorce": "mutual_get", "concubine_born_inherit": False,
            "succession_law": "Agnatic-Cognatic Primogeniture",
            "child_faith": "father", "cousin_marriage": True,
            "matrilocal": False, "blot": False, "human_sacrifice": False,
            "mourning_days": 30, "female_rulers": "yes",
            "conversion_stance": "closed",
            "sin_templates": [],
            "special": ["secret_only"],
        },
        # What a faithless soul counts virtue and vice (P6 lore, Opus).
        "piety_traits": {"Cynical": 5, "Diligent": 5, "Patient": 3,
                         "Zealous": -10, "Trusting": -3},
        "acting_directive": ("You believe in nothing above the sky, and you know "
                             "exactly how dangerous it is to say so."),
        "summary": ["No god, no clergy, no temple",
                    "Every faith holds it anathema",
                    "Safe only while it is kept secret",
                    "May be declared, even made a realm's faith"],
        "moral_code": {
            "permitted": "Reason, practical self-preservation, outward conformity to local customs.",
            "not_sins": "Private doubt, pragmatic compromise, and lack of religious fear are natural.",
            "sins": "Careless exposure of unbelief, foolish zealotry for myths.",
            "virtues": "Prudence, clear observation, secret self-reliance.",
        },
    },
}

# stamp ids into entries so callers can pass entries around whole
for _rid, _entry in CATALOG.items():
    _entry["id"] = _rid

# THE CHURCH COURT (Crimes & Punishment, user decision 2026-10-10).
#
# Faiths whose clergy sit in judgement have a CHURCH FORUM: the bishop's or
# archdeacon's court (Catholic, Orthodox), the qadi (Sunni, and Shia when that
# faith is added — the catalog has no separate Shia entry today, so Sunni's
# qadi serves), the beth din (Jewish). Every county of such a faith has a
# COUNTY CHURCH HEAD, and every city's cathedral a bishop. The other faiths —
# the pagans (Norse, Slavic, Tengri, the Moon Sisters), the Cathar underground
# and atheism — keep no church court and no church head.
#
# NOT named `church_court`: clergy["court"] is the CHAPLAIN title (the one who
# serves a lord's hall), a different thing entirely. The county church head's
# LIAISON at the lord's court is that chaplain.
_CHURCH_FORUM_HEAD = {
    "rel_catholic": "Archdeacon",
    "rel_orthodox": "Protopresbyter",
    "rel_sunni": "Qadi",
    "rel_jewish": "Av Beth Din",
}
for _rid, _entry in CATALOG.items():
    _entry["church_head"] = _CHURCH_FORUM_HEAD.get(_rid, "")
    _entry["church_forum"] = _rid in _CHURCH_FORUM_HEAD


# ---------------------------------------------------------------------------
# resolution + lookups (pure)
# ---------------------------------------------------------------------------

def resolve_id(rel_id):
    """Old ids map forward; unknown ids fall back to Catholicism (the same
    default the generators have always used)."""
    rid = ALIASES.get(rel_id, rel_id)
    return rid if rid in CATALOG else "rel_catholic"


def get(rel_id):
    return CATALOG[resolve_id(rel_id)]


# A single glyph per faith — its sigil for the intro chronicle's faith slide.
# Abrahamic faiths take their standard symbols; the pagan faiths take the token
# of their chief power (Perun's bolt, Thor's hammer, Tengri's sky-sun).
FAITH_SYMBOL = {
    "rel_catholic": "✝",
    "rel_orthodox": "☦",
    "rel_sunni": "☪",
    "rel_jewish": "✡",
    "rel_norse": "🔨",       # Mjolnir, Thor's hammer
    "rel_tengri": "☀",       # the eternal blue sky
    "rel_slavic": "⚡",       # Perun the Thunderer
    "rel_cathar": "🕊",       # the dove of the pure spirit
    "rel_matriarchal": "☾",  # the Sisters of the Moon
    "rel_atheism": "○",
}


def symbol_of(rel_id):
    """The faith's sigil glyph (resolves aliases; a generic star for the unknown)."""
    return FAITH_SYMBOL.get(resolve_id(rel_id), "✷")


_NAME_TO_ID = {e["name"]: rid for rid, e in CATALOG.items()}
_NAME_TO_ID["Old Paganism"] = "rel_norse"   # legacy node name resolves too


def id_for_name(name):
    """Several older call sites key religion by node NAME; resolve those."""
    return resolve_id(_NAME_TO_ID.get(name or "", "rel_catholic"))


def doctrine(rel_id, key, default=None):
    return get(rel_id)["doctrine"].get(key, default)


def against_nature_exempt(rel_id):
    """True when this faith does not count same-sex love a scandal (only the
    Sisters of the Moon: doctrine `same_sex_love`). The one reader of that
    flag. A soul with no faith (None / '') is never exempt."""
    if not rel_id:
        return False
    return bool(doctrine(rel_id, "same_sex_love", False))


# Share of WOMEN among a ruler's secular councillors, by the faith's
# female_rulers doctrine (user, 2026-10-18). The one place these numbers live.
FEMALE_OFFICER_SHARE = {"no": 0.05, "grudging": 0.15, "yes": 0.45, "required": 0.75}
FEMALE_OFFICER_DEFAULT = 0.45


def female_officer_share(rel_id):
    """Chance a secular councillor (everyone but the chaplain) is a woman in
    this ruler's faith. None / unknown faith / unknown value -> 45%."""
    if not rel_id:
        return FEMALE_OFFICER_DEFAULT
    rid = ALIASES.get(rel_id, rel_id)
    if rid not in CATALOG:
        return FEMALE_OFFICER_DEFAULT
    val = (CATALOG[rid].get("doctrine") or {}).get("female_rulers")
    return FEMALE_OFFICER_SHARE.get(val, FEMALE_OFFICER_DEFAULT)


def clergy_may_marry(rel_id):
    """False where the faith's clergy keep no household (can_marry False or
    celibate True; 'monastic' celibacy binds monks, not court clergy).
    Unknown faith -> True."""
    if not rel_id:
        return True
    rid = ALIASES.get(rel_id, rel_id)
    if rid not in CATALOG:
        return True
    cl = CATALOG[rid].get("clergy") or {}
    return bool(cl.get("can_marry", True)) and cl.get("celibate", False) is not True


def clergy_title(rel_id, rank):
    """rank: shrine | parish | prelate | monastic | court | monk | nun"""
    return get(rel_id)["clergy"].get(rank)


def church_forum(rel_id):
    """Does this faith keep a church court (bishop's/archdeacon's court, qadi,
    beth din)? Resolves aliases; False for the pagans, the Cathars, atheism."""
    return bool(get(rel_id).get("church_forum"))


def church_head_title(rel_id):
    """The county church head's title in this faith ('' where no forum)."""
    return get(rel_id).get("church_head") or ""


def bishop_title(rel_id):
    """The title of a city cathedral's head: the faith's own prelate
    (Bishop / Metropolitan / Grand Mufti / Chief Rabbi)."""
    return get(rel_id)["clergy"].get("prelate") or ""


def building_name(rel_id, subcategory):
    """Display name for a canonical religious subcategory (Shrine/Chapel/
    Church/Monastery/Cathedral). Falls back to the canonical name."""
    return get(rel_id)["buildings"].get(subcategory, subcategory)


def castle_chapel_name(rel_id):
    return get(rel_id).get("castle_chapel") or "Castle Chapel"


def tolerance(a_id, b_id):
    """How faith a regards faith b, 4 (same) .. 0 (anathema). Directional."""
    a, b = resolve_id(a_id), resolve_id(b_id)
    if a == b:
        return TOL_SAME
    if (a, b) in _TOLERANCE_OVERRIDES:
        return _TOLERANCE_OVERRIDES[(a, b)]
    ea, eb = CATALOG[a], CATALOG[b]
    if eb.get("secret_only") or ea.get("secret_only"):
        return TOL_ANATHEMA
    if a == "rel_tengri":
        return TOL_TOLERATED          # steppe pragmatism: everyone under the Sky
    # a Christian faith regards a doctrine heretical to it as anathema
    if a in (eb.get("heretical_in") or []):
        return TOL_ANATHEMA
    if ea["group"] == eb["group"]:
        return TOL_ASTRAY
    return _GROUP_OF_GROUP.get((ea["group"], eb["group"]), TOL_HOSTILE)


def piety_delta(rel_id, trait):
    return get(rel_id)["piety_traits"].get(trait, 0)


def genesis_piety_shift(rel_id, traits):
    """Net piety shift for a character's trait list under their faith —
    replaces the flat Zealous+30/Cynical-30 once faiths are assigned."""
    return sum(piety_delta(rel_id, t) for t in (traits or []))


def all_clergy_titles():
    """Union of every clergy title across all faiths + the legacy schedule
    set — the new CLERGY_ROLES. Fixes the old bug where Shaman/High
    Priestess court clergy matched no schedule."""
    titles = {"Chaplain", "Court Chaplain", "Priest", "Bishop", "Abbot",
              "Nun", "Monk", "Shaman", "High Priestess", "Philosopher",
              "Shrine Keeper", "Hermit"}
    for entry in CATALOG.values():
        for rank in ("shrine", "parish", "prelate", "monastic", "court",
                     "monk", "nun"):
            t = entry["clergy"].get(rank)
            if t:
                titles.add(t)
        # the county church head (Archdeacon, Qadi...) is clergy too
        if entry.get("church_head"):
            titles.add(entry["church_head"])
    return titles


def doctrine_summary(rel_id):
    """Wizard playstyle-preview strings."""
    return list(get(rel_id)["summary"])


# THE FAITH'S OWN WORDS for what it forbids, permits and honours (user,
# 2026-10-06: "sin" is a Christian word, and some faiths have none). Read by
# faith_moral_block (the dialogue) and idle_render (the idle brain), so a soul
# meets the same words in both. By faith id first, then by the entry's group.
# PROMPT TEXT: the dialogue labels are the block's own upper-case headings.
_MORAL_WORDS_BY_GROUP = {
    "christian": {"wrongs": "Its sins", "allowed": "Not sins in it",
                  "virtues": "Its virtues",
                  "dlg_wrongs": "SINS & TABOOS",
                  "dlg_allowed": "NOT SINS IN YOUR FAITH",
                  "dlg_virtues": "VIRTUES"},
    "abrahamic": {"wrongs": "What it forbids", "allowed": "What it permits",
                  "virtues": "What it honours",
                  "dlg_wrongs": "FORBIDDEN",
                  "dlg_allowed": "PERMITTED IN YOUR FAITH",
                  "dlg_virtues": "WHAT YOUR FAITH HONOURS"},
    "pagan": {"wrongs": "What brings shame and the gods' anger",
              "allowed": "No shame in it", "virtues": "What it honours",
              "dlg_wrongs": "WHAT BRINGS SHAME AND THE GODS' ANGER",
              "dlg_allowed": "NO SHAME IN YOUR FAITH",
              "dlg_virtues": "WHAT YOUR FAITH HONOURS"},
    "none": {"wrongs": "What you hold to be wrong",
             "allowed": "What you see no harm in",
             "virtues": "What you respect",
             "dlg_wrongs": "WHAT YOU HOLD TO BE WRONG",
             "dlg_allowed": "WHAT YOU SEE NO HARM IN",
             "dlg_virtues": "WHAT YOU RESPECT"},
}
_MORAL_WORDS_BY_ID = {
    "rel_sunni": {"wrongs": "What it forbids (haram)",
                  "allowed": "What it permits (halal)",
                  "virtues": "What it honours",
                  "dlg_wrongs": "FORBIDDEN (HARAM)",
                  "dlg_allowed": "PERMITTED IN YOUR FAITH (HALAL)",
                  "dlg_virtues": "WHAT YOUR FAITH HONOURS"},
    "rel_jewish": {"wrongs": "Transgressions of the Law",
                   "allowed": "What the Law permits",
                   "virtues": "What it honours",
                   "dlg_wrongs": "TRANSGRESSIONS OF THE LAW",
                   "dlg_allowed": "WHAT THE LAW PERMITS",
                   "dlg_virtues": "WHAT YOUR FAITH HONOURS"},
    "rel_tengri": {"wrongs": "What offends the Sky and the spirits",
                   "allowed": "No offence in it",
                   "virtues": "What it honours",
                   "dlg_wrongs": "WHAT OFFENDS THE SKY AND THE SPIRITS",
                   "dlg_allowed": "NO OFFENCE IN YOUR FAITH",
                   "dlg_virtues": "WHAT YOUR FAITH HONOURS"},
    "rel_matriarchal": {"wrongs": "What the Sisters forbid",
                        "allowed": "What the Sisters allow",
                        "virtues": "What the Sisters honour",
                        "dlg_wrongs": "WHAT THE SISTERS FORBID",
                        "dlg_allowed": "WHAT THE SISTERS ALLOW",
                        "dlg_virtues": "WHAT THE SISTERS HONOUR"},
}


def moral_words(rel_id_or_name, group=None):
    """The words this faith uses for its wrongs, its allowances and its
    virtues (idle: 'wrongs'/'allowed'/'virtues'; dialogue: 'dlg_*')."""
    rid = None
    try:
        rid = id_for_name(rel_id_or_name) if rel_id_or_name in _NAME_TO_ID \
            else resolve_id(rel_id_or_name)
    except Exception:
        rid = rel_id_or_name
    if rid in _MORAL_WORDS_BY_ID:
        return _MORAL_WORDS_BY_ID[rid]
    if not group:
        group = (CATALOG.get(rid) or {}).get("group")
    return _MORAL_WORDS_BY_GROUP.get(group or "", _MORAL_WORDS_BY_GROUP["christian"])


def faith_moral_block(rel_id_or_name):
    """Return a formatted moral summary block for an NPC dialogue system prompt.
    Includes explicit 'NOT SINS' declarations and steering directives.
    """
    rel_id = id_for_name(rel_id_or_name) if rel_id_or_name in _NAME_TO_ID else resolve_id(rel_id_or_name)
    entry = CATALOG.get(rel_id)
    if not entry or not entry.get("moral_code"):
        return ""

    import dialogue_dynamic_ext as ddx
    mc = entry["moral_code"]
    lines = [
        "   " + ddx.fill(ddx.DYN_FAITH_HEAD, faith=entry['name'],
                          directive=entry.get('acting_directive', '')),
        "     " + ddx.DYN_FAITH_NORMAL,
    ]
    if mc.get("permitted"):
        lines.append("     " + ddx.fill(ddx.DYN_FAITH_PERMITTED, text=mc['permitted']))
    # The three labels below are DATA (_MORAL_WORDS_*: the faith's own words for its
    # allowances, wrongs and virtues), not fixed prose; the line frame is one template.
    _w = moral_words(rel_id)
    if mc.get("not_sins"):
        lines.append("     " + ddx.fill(ddx.DYN_FAITH_LINE, label=_w['dlg_allowed'], text=mc['not_sins']))
    if mc.get("sins"):
        lines.append("     " + ddx.fill(ddx.DYN_FAITH_LINE, label=_w['dlg_wrongs'], text=mc['sins']))
    if mc.get("virtues"):
        lines.append("     " + ddx.fill(ddx.DYN_FAITH_LINE, label=_w['dlg_virtues'], text=mc['virtues']))

    # THE WORDS FOR YOUR OWN HOLY THINGS.
    #
    # Everything above says what is sinful and what is virtuous, and never once
    # names a holy man or a holy house. So when a scene needed an authority to
    # fear, a Slavic pagan reached for "the Bishop" — in a county whose state
    # religion is Slavic Paganism, in a world holding no bishop at all. She was
    # not given the wrong faith; she was given no word for her own.
    #
    # A ban would not fix it (a prose "never say bishop" is a suggestion, and
    # naming the forbidden word invites it). Having the RIGHT word to hand is
    # what displaces the wrong one. Every name below is ALREADY in this
    # catalog — clergy, buildings, head_of_faith, dedications — this only puts
    # it where the speaking soul can see it.
    # "a Imam" is the kind of slip a model copies straight back out.
    def _an(word):
        return ("an " if word[:1].lower() in "aeiou" else "a ") + word

    holy = []
    _cl = entry.get("clergy") or {}
    _who = []
    if _cl.get("parish"):
        _who.append(ddx.fill(ddx.DYN_FAITH_HOLY_PARISH, title=_an(_cl["parish"])))
    if _cl.get("prelate"):
        _who.append(ddx.fill(ddx.DYN_FAITH_HOLY_PRELATE, title=_an(_cl["prelate"])))
    if _cl.get("court"):
        _who.append(ddx.fill(ddx.DYN_FAITH_HOLY_COURT, title=_an(_cl["court"])))
    if _who:
        holy.append(", ".join(_who))
    _b = entry.get("buildings") or {}
    _houses = [h for h in (_b.get("Church"), _b.get("Chapel"),
                           _b.get("Cathedral")) if h]
    if _houses:
        holy.append(ddx.fill(ddx.DYN_FAITH_HOLY_HOUSES, houses=", the ".join(_houses)))
    if entry.get("head_of_faith"):
        holy.append(ddx.fill(ddx.DYN_FAITH_HOLY_HEAD, head=entry['head_of_faith']))
    if entry.get("holy_city_flavor"):
        holy.append(ddx.fill(ddx.DYN_FAITH_HOLY_PLACE, place=entry['holy_city_flavor']))
    if entry.get("dedications"):
        holy.append(ddx.fill(ddx.DYN_FAITH_HOLY_SWEAR, names=", ".join(entry["dedications"][:4])))
    if holy:
        lines.append("     " + ddx.fill(ddx.DYN_FAITH_HOLY, holy="; ".join(holy)))

    return "\n".join(lines) + "\n"


def kin_faiths(rel_id):
    """Live faiths a follower of rel_id might plausibly ALSO be found near —
    same group or tolerated, excluding self and legacy entries. Sorted for
    deterministic picks."""
    rid = resolve_id(rel_id)
    return sorted(other for other, e in CATALOG.items()
                  if other != rid and not e["legacy"]
                  and tolerance(rid, other) >= TOL_TOLERATED)


def heretic_secret_faith(rel_id, seed_key):
    """What a Heretic secretly keeps: inside Christendom that means the
    Bogomil light; elsewhere, a deterministic pick among the faiths their
    own church damns - atheism included (P6: secret_only no longer bars it
    here; an unbeliever is one of the things a church damns)."""
    rid = resolve_id(rel_id)
    entry = CATALOG[rid]
    if entry["group"] == "christian" and rid != "rel_cathar":
        return "rel_cathar"
    distant = sorted(other for other, e in CATALOG.items()
                     if other != rid and not e["legacy"]
                     and tolerance(rid, other) <= TOL_HOSTILE)
    if not distant:
        distant = sorted(other for other in CATALOG
                         if other != rid and not CATALOG[other]["legacy"]
                         and not CATALOG[other]["secret_only"])
    pick = int((zlib.crc32(f"heretic|{seed_key}".encode()) % 100_000)
               / 100_000.0 * len(distant)) % len(distant)
    return distant[pick]


def _legacy_row(entry):
    """The five columns ReligionNode has always carried — new-world seeding
    and every old RELIGIONS consumer keep working off this shape."""
    restriction = {"male": "Male", "female": "Female"}.get(
        entry["clergy"]["restriction"], "None")
    return {"id": entry["id"], "name": entry["name"],
            "clergy_gender_restriction": restriction,
            "chaplain_title": entry["clergy"]["court"] or "Philosopher",
            "fervor": entry["fervor"]}


def world_religions():
    """Rows seeded into NEW worlds: every catalog entry — the 8 live faiths,
    the secret-only atheism anchor (the Cynical trait needs its node), and
    the legacy faiths (so old params.json files regenerate cleanly). The
    wizard and the geography painter only ever OFFER the live 8."""
    return [_legacy_row(entry) for _, entry in sorted(CATALOG.items())]


def wizard_religions():
    """Faiths offered by the wizard: live, choosable, in a stable order."""
    order = ["rel_catholic", "rel_orthodox", "rel_sunni", "rel_jewish",
             "rel_norse", "rel_tengri", "rel_slavic", "rel_cathar",
             "rel_matriarchal"]
    return [_legacy_row(CATALOG[rid]) for rid in order]


def wizard_payload():
    """Rich per-faith cards for the wizard UI."""
    out = []
    for row in wizard_religions():
        e = CATALOG[row["id"]]
        out.append({
            "id": e["id"], "name": e["name"], "adjective": e["adjective"],
            "group": e["group"], "chaplain_title": e["clergy"]["court"],
            "summary": doctrine_summary(e["id"]),
            "concubine_cap": e["doctrine"].get("concubine_cap", 0),
            "marriage_type": e["doctrine"].get("marriage_type", "monogamy"),
        })
    return out


# Faiths a player may hold SECRETLY under a public one (the wizard's separate
# list, P6). Atheism is the one asked for; the public faith is chosen apart.
SECRET_FAITH_CHOICES = ("rel_atheism",)


def wizard_secret_faiths():
    """Rows for the wizard's separate 'faith kept in secret' list."""
    out = []
    for rid in SECRET_FAITH_CHOICES:
        e = CATALOG[rid]
        out.append({"id": e["id"], "name": e["name"],
                    "adjective": e["adjective"], "group": e["group"],
                    "summary": list(e.get("summary") or [])})
    return out


def choosable_secret_ids():
    """Ids valid as a player's SECRET faith pick ('' = none is also valid)."""
    return set(SECRET_FAITH_CHOICES)


def choosable_ids():
    """Ids valid as a player/realm faith pick: wizard faiths + legacy display
    ids (old params.json files keep loading) — never secret-only ones."""
    ids = {r["id"] for r in wizard_religions()}
    ids.update(rid for rid, e in CATALOG.items()
               if e["legacy"] and not e["secret_only"])
    ids.update(ALIASES.keys())
    return ids


WORLD_FAITH_MIXES = [
    {"id": "historical", "label": "Historical",
     "description": "Christendom broad, Islam and the old gods at the edges — the world as 1066 knew it."},
    {"id": "balanced", "label": "Balanced",
     "description": "Every great faith holds an equal share of the map."},
    {"id": "monoculture", "label": "One Faith",
     "description": "The whole world kneels as your realm kneels."},
    {"id": "chaos", "label": "Roll of the Gods",
     "description": "Every duchy draws its gods from the dice."},
]

# homeland shares by mix preset (cathar/jewish never get homelands — pockets
# and quarters are painted separately by religion_geography)
MIX_SHARES = {
    "historical": {"rel_catholic": 0.34, "rel_orthodox": 0.18, "rel_sunni": 0.16,
                   "rel_norse": 0.12, "rel_slavic": 0.10, "rel_tengri": 0.10},
    "balanced": {rid: 1.0 / 6.0 for rid in
                 ("rel_catholic", "rel_orthodox", "rel_sunni",
                  "rel_norse", "rel_slavic", "rel_tengri")},
}
