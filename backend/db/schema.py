import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import kuzu
import os

from db import world_paths

def apply_schema(conn):
    """Create every table on an open connection. No-op if already present."""
    # Check if Character table exists by querying tables
    tables_result = conn.execute("CALL show_tables() RETURN *;")
    existing_tables = [row[0] for row in tables_result] if tables_result.has_next() else []

    if "Character" in existing_tables:
        print("Schema already exists! Skipping initialization.")
        return

    print("Creating Node Tables...")
    # Create Character Node Table
    conn.execute("""
        CREATE NODE TABLE Character (
            id STRING, 
            name STRING, 
            dob DATE, 
            gender STRING, 
            sexuality STRING, 
            health INT64, 
            piety INT64, 
            stress INT64, 
            gold INT64, 
            military_strength INT64,
            is_noble BOOLEAN,
            is_placeholder BOOLEAN,
            voice_profile STRING, 
            roles STRING[], 
            goals STRING[], 
            visible_traits STRING[], 
            hidden_traits STRING[], 
            physical_traits STRING[],
            physique STRING,
            physical_description STRING,
            personality_description STRING,
            clothing STRING,
            outfit STRING DEFAULT '',
            secret STRING,
            values STRING[],
            soul STRING,
            outlook INT64,
            dynasty STRING,
            council_of STRING,
            serves_cid STRING DEFAULT '',
            enrich_tier INT64 DEFAULT 2,
            annals_v INT64 DEFAULT 0,
            jealousy INT64 DEFAULT -1,
            PRIMARY KEY (id)
        )
    """)
    
    # Create Placeholder Node Tables for other entities
    conn.execute("CREATE NODE TABLE GameState (id STRING, current_date DATE, current_time INT64, current_mode STRING, world_name STRING, country_style STRING, span_state STRING DEFAULT '', weather_state STRING DEFAULT '', matters_state STRING DEFAULT '', river_course_rule INT64 DEFAULT 1, upland_lake_sites STRING DEFAULT '', station_queues STRING DEFAULT '', infant_state STRING DEFAULT '', pending_namings STRING DEFAULT '', statecraft_books STRING DEFAULT '', vampire_span_state STRING DEFAULT '', PRIMARY KEY (id))")
    conn.execute("CREATE NODE TABLE LocationNode (id STRING, name STRING, type STRING, x FLOAT, y FLOAT, elevation FLOAT, local_x FLOAT, local_y FLOAT, width FLOAT, height FLOAT, z_level INT64, polygon STRING, footprint STRING, blob STRING, visual_buildings STRING, visual_roads STRING, PRIMARY KEY (id))")
    conn.execute("CREATE NODE TABLE LandmassNode (id STRING, name STRING, type STRING, x FLOAT, y FLOAT, PRIMARY KEY (id))")
    conn.execute("CREATE NODE TABLE TitleNode (id STRING, name STRING, tier STRING, gold INT64, military_strength INT64, succession_law STRING, polygon STRING, arms STRING DEFAULT '', PRIMARY KEY (id))")
    conn.execute("CREATE NODE TABLE ItemNode (id STRING, name STRING, value INT64, bonus STRING, blob STRING DEFAULT '', PRIMARY KEY (id))")
    conn.execute("CREATE NODE TABLE EventNode (id STRING, description STRING, type STRING, PRIMARY KEY (id))")
    conn.execute("CREATE NODE TABLE ReligionNode (id STRING, name STRING, clergy_gender_restriction STRING, chaplain_title STRING, fervor INT64, PRIMARY KEY (id))")
    
    # Create Subjective Memory Tables
    print("Creating Subjective Memory Node Tables...")
    conn.execute("CREATE NODE TABLE MemoryNode (id STRING, subjective_summary STRING, memory_type STRING, current_date DATE, current_time INT64, importance INT64, emotional_resonance INT64, deed_id STRING DEFAULT '', PRIMARY KEY (id))")
    conn.execute("CREATE NODE TABLE DialogueNode (id STRING, transcript STRING, summary STRING, PRIMARY KEY (id))")

    # Create Relationship Tables (Edges)
    print("Creating Relationship Tables...")
    conn.execute("CREATE REL TABLE IS_PARENT_OF (FROM Character TO Character)")
    conn.execute("CREATE REL TABLE MARRIED_TO (FROM Character TO Character)")
    conn.execute("CREATE REL TABLE OPINION_OF (FROM Character TO Character, score INT64)")
    conn.execute("CREATE REL TABLE ATTRACTION_TO (FROM Character TO Character, score INT64)")
    
    # Create Trust & Fear Relational Edges
    conn.execute("CREATE REL TABLE TRUST_OF (FROM Character TO Character, score INT64)")
    conn.execute("CREATE REL TABLE FEAR_OF (FROM Character TO Character, score INT64)")
    
    # Create Rival, Friend, and Lover relationship edges
    conn.execute("CREATE REL TABLE IS_RIVAL (FROM Character TO Character)")
    conn.execute("CREATE REL TABLE IS_FRIEND (FROM Character TO Character)")
    conn.execute("CREATE REL TABLE IS_LOVER (FROM Character TO Character)")

    # Create Memory-Association Edges
    conn.execute("CREATE REL TABLE HAS_MEMORY (FROM Character TO MemoryNode)")
    conn.execute("CREATE REL TABLE ABOUT_CHARACTER (FROM MemoryNode TO Character)")
    conn.execute("CREATE REL TABLE OCCURRED_AT (FROM MemoryNode TO LocationNode)")
    conn.execute("CREATE REL TABLE ASSOCIATED_DIALOGUE (FROM MemoryNode TO DialogueNode)")
    conn.execute("CREATE REL TABLE REFERS_TO_EVENT (FROM MemoryNode TO EventNode)")
    
    conn.execute("CREATE REL TABLE CONNECTED_TO_EVENT (FROM Character TO EventNode, role STRING)")
    conn.execute("CREATE REL TABLE CONTAINS (FROM LocationNode TO LocationNode)")
    conn.execute("CREATE REL TABLE CONNECTS_TO (FROM LocationNode TO LocationNode, locked BOOLEAN, lock_dc INT64, path STRING, kind STRING DEFAULT 'normal')")
    print("Creating BORDERS table...")
    conn.execute("CREATE REL TABLE BORDERS(FROM LocationNode TO LocationNode)")
    
    print("Creating PART_OF_LANDMASS table...")
    conn.execute("CREATE REL TABLE PART_OF_LANDMASS(FROM LocationNode TO LandmassNode)")
    
    print("Creating HAS_RIVER table...")
    conn.execute("CREATE REL TABLE HAS_RIVER(FROM LocationNode TO LocationNode, path STRING)")
    
    print("Creating HAS_ROAD table...")
    conn.execute("CREATE REL TABLE HAS_ROAD(FROM LocationNode TO LocationNode, travel_cost INT64, path STRING)")
    
    conn.execute("CREATE REL TABLE LOCATED_IN (FROM Character TO LocationNode)")
    conn.execute("CREATE REL TABLE HOLDS_TITLE (FROM Character TO TitleNode)")
    conn.execute("CREATE REL TABLE HEIR_TO (FROM Character TO TitleNode, line_of_succession INT64)")
    conn.execute("CREATE REL TABLE IS_CHILD_OF (FROM Character TO Character)")
    conn.execute("CREATE REL TABLE OWNS_ITEM (FROM Character TO ItemNode)")
    
    # New Edges for Titles and Religions
    conn.execute("CREATE REL TABLE FOLLOWS_RELIGION (FROM Character TO ReligionNode)")
    conn.execute("CREATE REL TABLE SECRETLY_FOLLOWS (FROM Character TO ReligionNode)")
    conn.execute("CREATE REL TABLE STATE_RELIGION (FROM TitleNode TO ReligionNode)")

    # DDL added after a world's birth lives in POST_BIRTH_MIGRATIONS so fresh
    # and legacy worlds share one definition.
    ensure_migrations(conn)

    print("KuzuDB Schema successfully initialized!")


# ---------------------------------------------------------------------------
# Post-birth migrations — the single source of truth for DDL added after a
# world's birth. apply_schema early-returns on existing worlds, so anything
# added there later only reaches old worlds through ensure_migrations, which
# main.py runs at boot and every engine's ensure_schema runs before use.
# Add new post-birth DDL HERE, never in an engine's private _REL_CREATES.
# Engine-local columns (ALTER TABLE ... ADD) stay in that engine's _ALTERS.
# ---------------------------------------------------------------------------
POST_BIRTH_MIGRATIONS = [
    # Heraldry (plan ~/.claude/plans/heraldry.md, P1b). A title's ARMS and the
    # HOUSE table: one row per noble house, its arms the spec JSON written by
    # db/heraldry_store.py (the one minting door). Every string DEFAULTs '' in
    # every place it is declared (null_insert_probe; Kuzu NULL-insert law).
    "ALTER TABLE TitleNode ADD arms STRING DEFAULT ''",
    "CREATE NODE TABLE House (name STRING DEFAULT '', arms STRING DEFAULT '', "
    "minted_day INT64 DEFAULT 0, PRIMARY KEY (name))",
    # Fog of war / acquaintance (used by main.ensure_has_met, name_knowledge)
    "CREATE REL TABLE HAS_MET (FROM Character TO Character, MANY_MANY)",
    # Name knowledge (owned by name_knowledge; its private _SCHEMA remains a
    # runtime backstop). Needed at BIRTH since the valet epic: ensure_page
    # runs during world-gen, and a failed statement on the missing table
    # would poison the gen transaction.
    "CREATE REL TABLE KNOWS_NAME (FROM Character TO Character, "
    "via STRING, learned_minute INT64)",
    # Crimes & Punishment: a court chaplain -> the county church head he is
    # liaison to (db/clergy_gen.py; its ensure_schema carries the same DDL).
    "CREATE REL TABLE LIAISON_OF (FROM Character TO Character, MANY_MANY)",
    # Marriage law (religion epic M7) — owned by religion_mechanics, but
    # death_engine.kill() severs these INSIDE the death transaction; a
    # missing table there would abort the txn out from under it.
    "CREATE REL TABLE CONCUBINE_OF (FROM Character TO Character, since DATE)",
    "CREATE REL TABLE BETROTHED_TO (FROM Character TO Character, wed_day DATE)",
    "CREATE REL TABLE FORMER_SPOUSE_OF (FROM Character TO Character, since DATE, reason STRING)",
    # A matrilineal match: the groom joins the BRIDE's house, and the children
    # of the marriage take her house name and dynasty rather than his (noble
    # matches, PHASE 2 D). The flag lives on the marriage, not on either soul,
    # because it is a property of the contract between the two houses — and
    # both directed MARRIED_TO rows carry it, so a reader that walks the edge
    # from either end gets the same answer.
    "ALTER TABLE MARRIED_TO ADD matrilineal BOOLEAN DEFAULT false",
    # The same flag on the PROMISE (wave 3, 3.1): betroth writes it, the
    # wedding scan hands it to wed.
    "ALTER TABLE BETROTHED_TO ADD matrilineal BOOLEAN DEFAULT false",
    # THE DAY THEY WED. The graph held no wedding at all, so the timeline
    # reckoned one on every read and nothing else could see it. The day is
    # now dealt ONCE (db/life_facts.wedding_day), stamped onto both directed
    # rows like `matrilineal`, and read by everyone. WIDOW_OF carries it too
    # — a marriage that ended still happened — and its ALTER is a no-op on a
    # fresh world, where the table does not exist until death_engine creates
    # it (already declaring the column); on an old world it is the migration.
    "ALTER TABLE MARRIED_TO ADD wed DATE",
    "ALTER TABLE WIDOW_OF ADD wed DATE",
    # MARRIAGE UNDER STRAIN P1: what the bride's house actually paid at the wedding
    # (the pence feasts.pay_house MOVED, not the promise), and the two title chests
    # (payer / receiver; '' when a landless house paid from a purse), so db/marriage_end
    # can send it back. Written to both directed rows like `matrilineal`; a CREATE that
    # names none of them takes the DEFAULT, as it does for `matrilineal`.
    "ALTER TABLE MARRIED_TO ADD dowry INT64 DEFAULT 0",
    "ALTER TABLE MARRIED_TO ADD dowry_from STRING DEFAULT ''",
    "ALTER TABLE MARRIED_TO ADD dowry_to STRING DEFAULT ''",
    # A divorce keeps the contract's house law: a child conceived under a matrilineal
    # match and born after it ended still belongs to HER house (lifecycle _give_birth).
    "ALTER TABLE FORMER_SPOUSE_OF ADD matrilineal BOOLEAN DEFAULT false",
    # A concubine her patron put aside (marriage_end.put_aside): the village pass and the
    # player's offer never take her back.
    "CREATE REL TABLE FORMER_CONCUBINE_OF (FROM Character TO Character, since DATE)",
    # Vassalage & capitals (intro chronicle round 2)
    "CREATE REL TABLE DE_JURE_VASSAL_OF (FROM TitleNode TO TitleNode)",
    "CREATE REL TABLE DE_FACTO_VASSAL_OF (FROM TitleNode TO TitleNode)",
    "CREATE REL TABLE CAPITAL_LOCATION (FROM TitleNode TO LocationNode)",
    # The soul sheet (db/soul.py). These live HERE, not in soul.py's own
    # _ALTERS, because char_query.CHAR_RETURN names them in the universal
    # Character row — every query at boot would fail on a world whose owning
    # engine had not been configured yet. physique learned this the hard way
    # and ended up ALTER-added from three different modules.
    "ALTER TABLE Character ADD values STRING[]",
    "ALTER TABLE Character ADD soul STRING DEFAULT ''",
    "ALTER TABLE Character ADD outlook INT64 DEFAULT 50",
    "ALTER TABLE Character ADD outlook_rolled INT64 DEFAULT 0",
    # temp_traits (db/temp_traits_engine.py) is read by the outdoor wisps
    # and the dossier mood; declared at boot so those reads never meet an
    # unconfigured world (AFK-1129 WP-MOOD).
    "ALTER TABLE Character ADD temp_traits STRING DEFAULT '[]'",
    # Esteem — the fifth regard edge, beside OPINION_OF/TRUST_OF/FEAR_OF/
    # ATTRACTION_TO. `reproach` marks the envy branch: he admires the pole you
    # embody and cannot forgive you for embodying it.
    "CREATE REL TABLE ESTEEM_OF (FROM Character TO Character, score INT64, reproach BOOLEAN, admires BOOLEAN DEFAULT false, rolled STRING DEFAULT '')",
    # Esteem flags (virtues.py): `admires` is the admiration flag beside
    # `reproach` (envy); `rolled` the comma-joined poles this knower has
    # already rolled grace-or-gall on for this actor. Every CREATE writes all
    # four properties, never NULL. (These ALTERs reach worlds born before.)
    "ALTER TABLE ESTEEM_OF ADD admires BOOLEAN DEFAULT false",
    "ALTER TABLE ESTEEM_OF ADD rolled STRING DEFAULT ''",
    # The standing of a bonded pair — A's present-tense account of how A and
    # B go on (db/memory_gen.py how_we_stand). Its own edge, deliberately NOT
    # a MemoryNode: a dozen readers treat every HAS_MEMORY as a dated event
    # (recency decay, "Recollection ... Date:", the chronicle) and would
    # misfile a habit as a day. `written` is the game date it was composed.
    "CREATE REL TABLE BOND_STANDING (FROM Character TO Character, how_we_stand STRING, written DATE)",
    # The player's own ledger mark ("favourite"): starred souls ride a ×1.5
    # priority boost in the idle league. Single-player world, so a column —
    # not knowledge, not regard, just the player's curation of their cast.
    "ALTER TABLE Character ADD starred BOOLEAN DEFAULT false",
    # "This soul already received its default star" — the inner circle (kin,
    # own council, trusted friends) is auto-starred ONCE on crossing that
    # line; after that the star is the player's alone, so an unstar sticks.
    "ALTER TABLE Character ADD star_seeded BOOLEAN DEFAULT false",
    # Familiarity (db/familiarity.py): what you have LEARNED of someone, as
    # against how they feel about you. One edge per fact KEY — never a value:
    # the graph already holds the truth, and a fact merely says "this viewer
    # may now read that field", which is what makes a hallucinating referee
    # unable to fabricate a dossier line. Kuzu is a multigraph (verified), so
    # parallel edges per pair are fine — but it has NO uniqueness constraint,
    # so writes check-then-create and counts read DISTINCT r.key.
    # `name` is NEVER stored here; KNOWS_NAME is its only home.
    "CREATE REL TABLE KNOWS_FACT (FROM Character TO Character, key STRING, "
    "via STRING, source_id STRING, claim STRING, learned_minute INT64, MANY_MANY)",
    # Hours spent in someone's company — the second half of the earned tier.
    # ONE canonical id-sorted edge per pair, read undirected: time together is
    # symmetric, and two directed rows would be a desync waiting to happen.
    # Never deleted, so Kuzu's undirected-DELETE limitation never bites.
    "CREATE REL TABLE SPOKE_WITH (FROM Character TO Character, minutes INT64, "
    "exchanges INT64, first_min INT64, last_min INT64, MANY_MANY)",
    # Durable home (generate_rulers.ensure_home_anchors / home_doctor). The
    # LOCATED_IN anchor doubles as live position and gets repointed when a
    # soul is physically moved; home_id is the address that survives it.
    "ALTER TABLE Character ADD home_id STRING DEFAULT ''",
    # Crimes & Punishment C5a: the JUSTICE a ruler appoints to judge his moot
    # (db/moot_session.py). Holds the ruler's cid; '' = nobody's justice.
    # NOT council_of (that is the council's seat, a different office).
    "ALTER TABLE Character ADD justice_of STRING DEFAULT ''",
    # Crimes & Punishment C8: the day a soul took SANCTUARY from the hue
    # (db/crime_actions.sanctuary_holds). 0 = none; >0 = the day the cry met
    # the church door; -1 = the forty days are run (the church no longer
    # shelters them from this cry). INT64, never a STRING (Kuzu law 10).
    "ALTER TABLE Character ADD sanctuary_since_day INT64 DEFAULT 0",
    # Hand-set door state (The Stage M2, db/door_state.py): bolts thrown,
    # doors drawn shut or held open — keyed on structure|plan_key pairs so
    # the state survives interior regeneration.
    "ALTER TABLE GameState ADD door_state STRING DEFAULT ''",
    # The lord's company at save time (db/scene_company.py): parley members
    # and arm-in-arm / follow links that live only in memory and would be
    # lost on reload without this column.
    "ALTER TABLE GameState ADD scene_company STRING DEFAULT ''",
    # The last day whose night's stress decay landed (db/affect.daily_decay).
    # In memory only, every restart slept the realm's stress off again on its
    # first tick; in the save, a load is a load and not a night. 0 = never
    # stamped: the first tick stamps it without decaying.
    "ALTER TABLE GameState ADD affect_decay_day INT64 DEFAULT 0",
    "ALTER TABLE GameState ADD affect_tide_hour INT64 DEFAULT 0",
    # The last day whose midnight reckoning of the bars landed
    # (db/needs.daily_pass). With no cursor at all, every /api/tick was a
    # midnight: a starving soul lost health per Wait click, not per day.
    # 0 = never stamped: the first call stamps it without charging.
    "ALTER TABLE GameState ADD needs_pass_day INT64 DEFAULT 0",
    # The last day whose off-screen court plots landed (db/court_plots.daily_pass,
    # Epic C phase C4): a cursor so N one-day passes == one N-day jump. 0 = never
    # stamped: the first pass stamps today without replaying history.
    "ALTER TABLE GameState ADD court_plots_day INT64 DEFAULT 0",
    # The last day the player's-scheme pass ran (db/plot_schemes.daily_pass, Epic C5): a cursor so N
    # one-day passes == one N-day jump.
    "ALTER TABLE GameState ADD plot_schemes_day INT64 DEFAULT 0",
    # The last day the C8 off-screen depose/betray passes ran (db/plot_depose.c8_daily): both gate their
    # genesis on day_ord % 7, so a jump must replay each missed day or it steps over the week.
    "ALTER TABLE GameState ADD c8_plots_day INT64 DEFAULT 0",
    # How far through the world doctors this world already is (db/world_doctors).
    # The stamp that was missing: world_manager.SCHEMA_VERSION has been written
    # into every world's meta.json since the menus epic and read back by nothing,
    # so every migration ever written ran on every world forever — including
    # brand-new ones that could not possibly need them. This lives in the DB
    # rather than meta.json because the DB is the save; meta.json is written
    # outside any transaction and would drift from it.
    #
    # 0 = a world forged before the doctors were declared: run everything once,
    # then stamp. The forge stamps a new world CURRENT, so it runs none.
    "ALTER TABLE GameState ADD world_revision INT64 DEFAULT 0",
    # Military options (2026-10): the people of every county — one JSON blob
    # keyed by county id, the war_state/finance_state pattern (db/manpower.py
    # is the ONE writer). Not a LocationNode column: finance_engine caches and
    # bulk-rewrites county blobs each month, and a new STRING column on a node
    # table would oblige every CREATE site in the codebase to write it (law 10).
    "ALTER TABLE GameState ADD manpower_state STRING DEFAULT ''",
    # Commodities (2026-10): county stores, industries, lord barns, merchant
    # rosters and succession; db/econ.py is the ONE writer.
    "ALTER TABLE GameState ADD econ_state STRING DEFAULT ''",
    # Realm statecraft (2026-10): the diplomacy courier spine — instruments
    # riding, answered, pending; db/diplomacy.py is the ONE writer.
    "ALTER TABLE GameState ADD diplomacy_state STRING DEFAULT ''",
    # Realm statecraft wave 3 (3.2): alliances - consents keyed by the two top
    # titles, calls to arms, the broken ones; db/alliances.py is the ONE writer.
    # Validity is DERIVED at read time from a live marriage or betrothal.
    "ALTER TABLE GameState ADD alliance_state STRING DEFAULT ''",
    # The Span (plans/the-span.md): open span and recent chronicles;
    # db/span_engine.py is the ONE writer.
    "ALTER TABLE GameState ADD span_state STRING DEFAULT ''",
    # A title that won its independence. The absence of a DE_FACTO_VASSAL_OF
    # edge is NOT durable — generate_rulers._mirror_vassalage re-creates it
    # from DE_JURE at every boot — so independence is this stamp (the day it
    # was won; 0 = never). INT64, so law 10 does not apply.
    "ALTER TABLE TitleNode ADD independent_since INT64 DEFAULT 0",
    # A governor holds an OFFICE over a county title the lord still holds; the
    # lord keeps HOLDS_TITLE. An edge, not a Character column (law 10 again).
    "CREATE REL TABLE GOVERNS (FROM Character TO TitleNode, since_day INT64)",
    "CREATE REL TABLE HEADS (FROM Character TO LocationNode, kind STRING DEFAULT '', since_day INT64 DEFAULT 0)",
    "CREATE REL TABLE WORKS_AT (FROM Character TO LocationNode, role STRING DEFAULT '')",
    # Needs (db/needs.py) — the lazy needs bars: stored value + anchor minute;
    # nothing ticks.
    "ALTER TABLE Character ADD need_hunger INT64 DEFAULT 70",
    "ALTER TABLE Character ADD need_energy INT64 DEFAULT 70",
    "ALTER TABLE Character ADD need_social INT64 DEFAULT 70",
    "ALTER TABLE Character ADD need_ease INT64 DEFAULT 70",
    "ALTER TABLE Character ADD need_love INT64 DEFAULT 70",
    "ALTER TABLE Character ADD need_purpose INT64 DEFAULT 70",
    "ALTER TABLE Character ADD need_hunger_at INT64 DEFAULT 0",
    "ALTER TABLE Character ADD need_energy_at INT64 DEFAULT 0",
    "ALTER TABLE Character ADD need_social_at INT64 DEFAULT 0",
    "ALTER TABLE Character ADD need_ease_at INT64 DEFAULT 0",
    "ALTER TABLE Character ADD need_love_at INT64 DEFAULT 0",
    "ALTER TABLE Character ADD need_purpose_at INT64 DEFAULT 0",
    "ALTER TABLE Character ADD needs_live BOOLEAN DEFAULT false",
    "ALTER TABLE Character ADD last_meal_min INT64 DEFAULT 0",
    # THIRST (vampire epic, 2026-09-29): the vampire's own bar, same lazy
    # shape as the six (needs.thirst_level). On a mortal it is inert. An
    # anchor of 0 means never anchored: it reads 100 flat until activation.
    "ALTER TABLE Character ADD need_thirst INT64 DEFAULT 100",
    "ALTER TABLE Character ADD need_thirst_at INT64 DEFAULT 0",
    # THE LORD'S OWN BODY (needs.py, player phase). Three columns the NPC
    # lanes never needed, because only the player drinks by the cup and only
    # the player can be driven into the ground by his own commands:
    #   drink_cups      cups inside the rolling 3-hour window that mints
    #                   Tipsy/Drunk; reset by needs.drink when last_drink_min
    #                   (temp_traits_engine's column) is more than 180m old.
    #   collapsed_until the minute a collapse's forced sleep runs out. A
    #                   stamp, not a gate: nothing reads it yet, and the
    #                   collapse itself is narrated + paid in energy at once.
    #   body_check_flags JSON {"collapse_armed", "faint_armed"} — the
    #                   hysteresis that makes a collapse fire ONCE per
    #                   crossing instead of every pulse the bar sits at zero.
    "ALTER TABLE Character ADD drink_cups INT64 DEFAULT 0",
    "ALTER TABLE Character ADD collapsed_until INT64 DEFAULT 0",
    "ALTER TABLE Character ADD body_check_flags STRING DEFAULT ''",
    # SIGHT REMEMBERED (2026-09-10): the first game minute the lord laid eyes
    # on this soul (0 = never). The dossier's "what you can see" gate used to
    # be "in the same room RIGHT NOW", so a face watched across the hall for
    # an hour went blank the moment he left. Stamped by the idle engine's
    # sightings sweep, read by the dossier; never a word exchanged.
    "ALTER TABLE Character ADD seen_by_lord_min INT64 DEFAULT 0",
    # DOOR KINDS (2026-09-21, castle grammar pass 4): small / normal / grand /
    # portal, plus the legacy "gate" grille. Decided in castle_grammar.
    # assemble.finish, drawn by the client's DOOR_PROFILES. Written on BOTH
    # rows of a door (emit writes a->b and b->a; the client keeps whichever
    # Kuzu returns first). Old worlds read 'normal' through the default.
    "ALTER TABLE CONNECTS_TO ADD kind STRING DEFAULT 'normal'",
    # CLOTHES AS VALUES (clothes-values epic, 2026-09-28). What a soul wears
    # is JSON values (db/outfit_values.py); Character.clothing is DERIVED from
    # them by outfit_store.wear(), the one writer. Here AND in the birth
    # schema: the doctors, the mint and every runtime soul-mint write it, and
    # a missing column inside a caller's transaction rolls that transaction
    # back (world_doctors' "second mouth").
    "ALTER TABLE Character ADD outfit STRING DEFAULT ''",
    # Garments are ItemNodes whose blob says {"kind": "garment", ...}. The
    # blob column used to exist only as ad-hoc ALTERs in light_kit and
    # post_engine; the wardrobe mint and every garment filter
    # (outfit_store.not_garment) need it on every world.
    "ALTER TABLE ItemNode ADD blob STRING DEFAULT ''",
    # THE LODGING LEDGER (Living Inn epic, phase G, db/lodging.py): who holds
    # which bed of which inn tonight. Kept here and NOT on the structure's blob
    # because trade_engine rewrites a structure's WHOLE blob from the copy it
    # loaded (a booking written there would be clobbered); keyed on structure
    # id + the room's NAME (door_state's pattern: interior resets re-mint ids).
    "ALTER TABLE GameState ADD lodging STRING DEFAULT ''",
    # THE FAVOURITE'S BED (db/bed_favourite.py): which one of the lord's wives
    # or concubines he keeps beside him at night, as JSON {"cid", "since"} or
    # '' for nobody. Only her NIGHT place follows it; her SLEEPS_AT is hers.
    "ALTER TABLE GameState ADD bed_favourite STRING DEFAULT ''",
    # HELD IN-VIEW CHOICES (db/ruler_mind.py): the pending / done rulings and the one-shot
    # retries waiting on them, as a small JSON, so a game closed mid-hold answers on reopening.
    "ALTER TABLE GameState ADD ruler_holds STRING DEFAULT ''",
    # MemoryNode's two lazy text columns (db/edge_memory_engine.ensure_memory_
    # node_narrative_column used to be their only door): the long perspective
    # and the JSON list of a pair history's dated turning points. Never a bare
    # STRING column (null_insert_probe): Kuzu 0.11.3 scrambles a whole STRING
    # column for every existing row when a node is inserted with that column
    # NULL after its values were rewritten. Here so both exist on every world
    # before any engine writes a memory. A world that already has `moments`
    # WITHOUT the default (every world forged before 2026-10-05) keeps it -
    # ALTER cannot add a DEFAULT to an existing column - so EVERY MemoryNode
    # CREATE still writes `moments` ('' when it has no turning points).
    "ALTER TABLE MemoryNode ADD narrative STRING DEFAULT ''",
    "ALTER TABLE MemoryNode ADD moments STRING DEFAULT ''",
    # Past as Deeds (D1): the Deed a memory is OF ('' = none; never NULL, Kuzu
    # law 10 - every MemoryNode CREATE writes deed_id: ''), and the version of
    # the Annals a soul was last given (0 = never). db/recall + memory_hygiene
    # read the first so a remembered deed is never pruned from under its memory.
    "ALTER TABLE MemoryNode ADD deed_id STRING DEFAULT ''",
    "ALTER TABLE Character ADD annals_v INT64 DEFAULT 0",
    # Who last saw whom, and where (idle_engine._last_seen, db/sightings_store).
    # In memory only, a reload wiped every soul's recall of the lord she had
    # just stood beside, and her hunt for him fell straight to the rota. The
    # clock is saved too, so a load is not time passing: the belief survives.
    "ALTER TABLE GameState ADD last_seen STRING DEFAULT ''",
    # Global weather state (db/weather.py): day cursor, drifting fronts and
    # per-county lying snow depth.
    "ALTER TABLE GameState ADD weather_state STRING DEFAULT ''",
    # The matters docket's only own state (db/matters.py): deferrals, petitions
    # and the gloss card's dismissed day, one small JSON. Written '' never NULL
    # (Kuzu law 10), in its own short write outside any transaction.
    "ALTER TABLE GameState ADD matters_state STRING DEFAULT ''",
    # Deed reactions P1: what a knower makes of a deed (db/deeds.py, where
    # KNOWS_DEED is created lazily and these are also altered in). '' / 0 =
    # has taken no view; every raw KNOWS_DEED CREATE writes all five.
    "ALTER TABLE KNOWS_DEED ADD stance STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD stance_by STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD stance_day INT64 DEFAULT 0",
    "ALTER TABLE KNOWS_DEED ADD stance_why STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD echo_day INT64 DEFAULT 0",
    # The Word W0a: teller, sources, belief, hops, reaction weight, hush on
    # KNOWS_DEED; rumour columns on Deed (also in deeds._DEED_ALTERS).
    "ALTER TABLE Deed ADD rumour BOOLEAN DEFAULT false",
    "ALTER TABLE Deed ADD rumour_of STRING DEFAULT ''",
    "ALTER TABLE Deed ADD rumour_origin STRING DEFAULT ''",
    "ALTER TABLE Deed ADD rumour_by STRING DEFAULT ''",
    "ALTER TABLE Deed ADD trail_data STRING DEFAULT ''",      # cases C3 (db/case_trail.py)
    "ALTER TABLE KNOWS_DEED ADD source STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD sources STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD belief STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD hops INT64 DEFAULT 0",
    "ALTER TABLE KNOWS_DEED ADD react_w INT64 DEFAULT 0",
    "ALTER TABLE KNOWS_DEED ADD hushed_by STRING DEFAULT ''",
    "ALTER TABLE KNOWS_DEED ADD hush_day INT64 DEFAULT 0",
    "ALTER TABLE KNOWS_DEED ADD hush_how STRING DEFAULT ''",
    # Knights II K3-core: the lance (db/knights.py). -1 = never set (settled
    # once by a keyed roll on first read to 2..4 men); 0 = a lance that has
    # lost all its men.
    "ALTER TABLE Character ADD lance_men INT64 DEFAULT -1",
    # Knights II K7: a knight's battles survived (blooding is his FIRST) and the
    # last battle applied to him (war_id|day) - growth is idempotent per battle.
    # On the soul, never in war_state: the war ledger holds only an
    # engagement's facts (war_probe 'engagement leaves the ledger exactly').
    "ALTER TABLE Character ADD battles INT64 DEFAULT 0",
    "ALTER TABLE Character ADD last_battle STRING DEFAULT ''",
    # Epic C (C1): the one plot store (PlotNode + IN_PLOT). Every STRING column
    # carries DEFAULT '' (Kuzu 0.11.3 Law 10 - never insert NULL into STRING).
    "CREATE NODE TABLE PlotNode ("
    "id STRING, "
    "kind STRING DEFAULT '', "
    "aim STRING DEFAULT '', "
    "target_id STRING DEFAULT '', "
    "leader_id STRING DEFAULT '', "
    "court_id STRING DEFAULT '', "
    "state STRING DEFAULT '', "
    "started_min INT64 DEFAULT 0, "
    "ripe_min INT64 DEFAULT 0, "
    "last_step_min INT64 DEFAULT 0, "
    "strength INT64 DEFAULT 0, "
    "secrecy INT64 DEFAULT 0, "
    "detail STRING DEFAULT '', "
    "PRIMARY KEY (id))",
    "CREATE REL TABLE IN_PLOT ("
    "FROM Character TO PlotNode, "
    "role STRING DEFAULT '', "
    "job STRING DEFAULT '', "
    "since_min INT64 DEFAULT 0)",
    # Epic C (C7): the blackmail ledger (db/blackmail.py) - demands, silence pacts,
    # bound council votes, owed favours. One small JSON, written '' never NULL.
    "ALTER TABLE GameState ADD blackmail_state STRING DEFAULT ''",
    # Jealousy (db/jealousy.py): the hidden 0..100 disposition. -1 = not yet
    # dealt; jealousy.jealousy_of deals it once on first read. Never NULL.
    "ALTER TABLE Character ADD jealousy INT64 DEFAULT -1",
    # The decision ledger (db/decisions.py): what a soul DECIDED lately, as data (kind, a data
    # map, the model's own reason when a model chose), one row each, hung off the soul by
    # DECIDED so reading a soul's last few costs one adjacency walk, never a table scan. Every
    # string DEFAULTs '' in every place it is declared (null_insert_probe; Kuzu NULL-insert law).
    "CREATE NODE TABLE Decision (id STRING, cid STRING DEFAULT '', kind STRING DEFAULT '', "
    "data STRING DEFAULT '', reason STRING DEFAULT '', day INT64 DEFAULT 0, "
    "minute INT64 DEFAULT 0, PRIMARY KEY (id))",
    "CREATE REL TABLE DECIDED (FROM Character TO Decision)",
    "ALTER TABLE LocationNode ADD title STRING DEFAULT ''",
    # Rivers I (logs/fit/PLAN_RIVERS_I.md): the rule the world's rivers were forged under (an older
    # world reads 1) and its upland-lake sites (JSON, '' when none). Written explicitly at birth;
    # read through settlement_setting.world_river_course_rule.
    "ALTER TABLE GameState ADD river_course_rule INT64 DEFAULT 1",
    "ALTER TABLE GameState ADD upland_lake_sites STRING DEFAULT ''",
    # Working Hands & Room Items (Phase C, db/station_jobs.py): per-station job
    # queues JSON dict, '' when empty (Kuzu Law 10 — never NULL).
    "ALTER TABLE GameState ADD station_queues STRING DEFAULT ''",
    # Babies Epic (db/infant_care.py & db/lifecycle_engine.py): carry/soothe state
    # and pending player newborn namings (Kuzu Law 10 — never NULL).
    "ALTER TABLE GameState ADD infant_state STRING DEFAULT ''",
    "ALTER TABLE GameState ADD pending_namings STRING DEFAULT ''",
    # Physical Statecraft Books (Epic 2.5 Wave 3a, db/statecraft_books.py): non-live book balance,
    # recent chest-shortfall / hidden-tally discoveries, and unnoticed carry theft notices.
    "ALTER TABLE GameState ADD statecraft_books STRING DEFAULT ''",
    # Vampire Span Autonomy & Fledgling Blood-Madness (OI-4858, db/vampire_span.py): day cursor,
    # cell clamour cooldowns, and pending Span wakes (Kuzu Law 10 — never NULL).
    "ALTER TABLE GameState ADD vampire_span_state STRING DEFAULT ''",
]


def ensure_migrations(conn):
    """Idempotently apply POST_BIRTH_MIGRATIONS (cheap try/except per stmt)."""
    if conn.__dict__.get("_sov_ddl_migrations"):
        return
    for stmt in POST_BIRTH_MIGRATIONS:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    conn.__dict__["_sov_ddl_migrations"] = True
    conn.__dict__.pop("_sov_stance_cols", None)   # deeds.has_stance_cols re-asks
    conn.__dict__.pop("_sov_word_cols", None)     # deeds.has_word_cols re-asks
    conn.__dict__.pop("_sov_works_at", None)      # workplace.has_table re-asks


def init_schema(db_path=None):
    # Resolve the active world's DB file (legacy kuzu_data when no worlds/ yet)
    if db_path is None:
        db_path = world_paths.db_file()
    os.makedirs(os.path.dirname(db_path), exist_ok=True)

    print(f"Initializing KuzuDB at {db_path}...")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    try:
        apply_schema(conn)
    finally:
        conn.close()
        db.close()
        del conn
        del db

if __name__ == "__main__":
    init_schema()
