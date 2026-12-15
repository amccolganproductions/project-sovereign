import random

from db import religion_catalog


class SettlementCharter:
    def __init__(self, settlement_type, has_river=False, has_sea=False, has_mountain=False, has_forest=False, has_plains=False,
                 faith_id="rel_catholic", rng=None, name_rng=None):
        # `rng`: a random.Random the caller seeded (raise_town: from the settlement id), so the charter
        # is drawn without touching the process-global generator; None = the module generator.
        self._rng = rng if rng is not None else random
        # `name_rng` (town layout v2, db/town_layout.charter_roster): a SEPARATE Random for the
        # dedication of a holy building's name ("St. Jude's Chapel"). The dedication is drawn
        # only for a faith that dedicates, so from `rng` it moved every later draw with the
        # county's faith; a v2 town's plan must have the same buildings whatever its faith
        # (the forge draws it before any faith is known). None = `rng`, as it always was.
        self._name_rng = name_rng
        self.settlement_type = settlement_type  # "Village", "Town", "City"
        self.has_river = has_river
        self.has_sea = has_sea
        self.has_mountain = has_mountain
        self.has_forest = has_forest
        self.has_plains = has_plains
        # The county's state religion decides what the religious buildings
        # are CALLED (display layer only — subcategories stay canonical so
        # footprints, interiors and staffing keep working).
        self.faith_id = religion_catalog.resolve_id(faith_id)

    def _holy_name(self, subcategory):
        return religion_catalog.building_name(self.faith_id, subcategory)

    def _dedicated_name(self, subcategory):
        """'St. Jude's Chapel', 'Thor's Hörgr' — or the plain name for
        faiths that do not dedicate buildings to figures."""
        base = self._holy_name(subcategory)
        dedications = religion_catalog.get(self.faith_id).get("dedications") or []
        if dedications:
            return f"{(self._name_rng or self._rng).choice(dedications)}'s {base}"
        return base

    def ensure_docks(self, buildings):
        """EVERY COASTAL TOWN AND CITY KEEPS ITS DOCKS (take-ship, 2026-11-13): "Take ship" is
        offered only from inside a Docks, and the pool drew it for about one coastal town in four
        (measured over 200 seeds: ~70% of towns, ~90% of cities) - the rest were active ports where
        no ship could be boarded. Guaranteed AFTER the draws, not pooled, so it adds no draw to the
        stream; and appended LAST - after every other guaranteed building (the tailor, the draper,
        the mercer) and, where the raise adds one, the synagogue (generate_on_demand) - because a
        structure's id is a hash of its INDEX in this list (generate_on_demand._materialize_structures):
        a Docks slipped in earlier would shift the id of every building after it in a coastal town of
        an EXISTING world that has not been raised yet. A river-only town keeps the pool's old chance;
        a village has its boathouse. Mutates and returns `buildings`; idempotent."""
        if not self.has_sea or self.settlement_type not in ("Town", "City"):
            return buildings
        if any(b["subcategory"] == "Docks" for b in buildings):
            return buildings
        buildings.append({
            "name": "City Docks & Wharf" if self.settlement_type == "City" else "Wharf & Docks",
            "category": "Function",
            "subcategory": "Docks"
        })
        return buildings

    def generate_buildings(self, guarantee_docks=True):
        """`guarantee_docks=False` leaves the guaranteed Docks to the caller (ensure_docks), who
        appends it after whatever it adds itself (generate_on_demand's synagogue)."""
        buildings = self._generate_buildings()
        return self.ensure_docks(buildings) if guarantee_docks else buildings

    def _generate_buildings(self):
        """
        Generates a list of dictionaries representing individual structures required by the charter.
        Each structure dict has:
        - "name": Descriptive string name (e.g. "Blacksmith Forge", "Small House #14")
        - "category": "Residential" | "Function" | "Key"
        - "subcategory": Specific sub-type (e.g. "Small House", "Tavern", "City Hall")
        """
        buildings = []
        if self.settlement_type == "Village":
            buildings.extend(self._generate_village())
        elif self.settlement_type == "Town":
            buildings.extend(self._generate_town())
        elif self.settlement_type == "City":
            buildings.extend(self._generate_city())
        return buildings

    def _generate_village(self):
        village_bldgs = []

        # 1. Residential: 4-10 large farm houses
        num_farms = self._rng.randint(4, 10)
        for i in range(1, num_farms + 1):
            village_bldgs.append({
                "name": f"Large Farmhouse #{i}",
                "category": "Residential",
                "subcategory": "Large Farm House"
            })

        # 2. Key/Common Village Buildings
        village_bldgs.append({
            "name": self._holy_name("Shrine"),
            "category": "Function",
            "subcategory": "Shrine"
        })
        village_bldgs.append({
            "name": "Village Tavern",
            "category": "Function",
            "subcategory": "Tavern"
        })
        
        # Environmental-aware village assets
        has_industry = False
        
        if self.has_river:
            village_bldgs.append({
                "name": "Village Watermill",
                "category": "Function",
                "subcategory": "Watermill"
            })
            village_bldgs.append({
                "name": "River Fisherman's Hut",
                "category": "Function",
                "subcategory": "Fisherman's Hut"
            })
            village_bldgs.append({
                "name": "Ferry House",
                "category": "Function",
                "subcategory": "Ferry House"
            })
            has_industry = True
            
        if self.has_sea:
            village_bldgs.append({
                "name": "Coastal Fisherman's Hut",
                "category": "Function",
                "subcategory": "Fisherman's Hut"
            })
            village_bldgs.append({
                "name": "Small Fishing Pier",
                "category": "Function",
                "subcategory": "Fishing Pier"
            })
            village_bldgs.append({
                "name": "Village Boathouse",
                "category": "Function",
                "subcategory": "Boathouse"
            })
            village_bldgs.append({
                "name": "Coastal Salt Pan",
                "category": "Function",
                "subcategory": "Salt Pan"
            })
            has_industry = True

        if self.has_mountain:
            village_bldgs.append({
                "name": "Stonecutter's Cottage",
                "category": "Function",
                "subcategory": "Stonecutter"
            })
            village_bldgs.append({
                "name": "Stone Masonry Shed",
                "category": "Function",
                "subcategory": "Masonry"
            })
            village_bldgs.append({
                "name": "Shepherd's Hut",
                "category": "Function",
                "subcategory": "Shepherd's Hut"
            })
            has_industry = True

        if self.has_forest:
            village_bldgs.append({
                "name": "Woodcutter's Cabin",
                "category": "Function",
                "subcategory": "Woodcutter's Cabin"
            })
            village_bldgs.append({
                "name": "Charcoal Kiln",
                "category": "Function",
                "subcategory": "Charcoal Kiln"
            })
            village_bldgs.append({
                "name": "Hunter's Cabin",
                "category": "Function",
                "subcategory": "Hunter's Cabin"
            })
            has_industry = True

        if self.has_plains:
            village_bldgs.append({
                "name": "Village Windmill",
                "category": "Function",
                "subcategory": "Windmill"
            })
            village_bldgs.append({
                "name": "Grain Granary",
                "category": "Function",
                "subcategory": "Granary"
            })
            village_bldgs.append({
                "name": "Village Apiary",
                "category": "Function",
                "subcategory": "Apiary"
            })
            has_industry = True

        # Fallback in case no specific environmental flag was snapped
        if not has_industry:
            if self._rng.random() < 0.5:
                village_bldgs.extend([
                    {"name": "Village Windmill", "category": "Function", "subcategory": "Windmill"},
                    {"name": "Grain Granary", "category": "Function", "subcategory": "Granary"}
                ])
            else:
                village_bldgs.extend([
                    {"name": "Woodcutter's Cabin", "category": "Function", "subcategory": "Woodcutter's Cabin"},
                    {"name": "Hunter's Cabin", "category": "Function", "subcategory": "Hunter's Cabin"}
                ])

        # Every village keeps a weaver, who sells plain ready-made wear at his counter (Living
        # Towns, buying clothes; the user's spec: "village weavers ... sell basic ready-made
        # wear"). Appended after every draw, so the stream above is unchanged.
        village_bldgs.append({
            "name": "Village Weaver",
            "category": "Function",
            "subcategory": "Weaver"
        })

        return village_bldgs

    def _generate_town(self):
        town_bldgs = []

        # 1. Residential: 40-100 small houses, 5-10 big houses
        num_small = self._rng.randint(40, 100)
        for i in range(1, num_small + 1):
            town_bldgs.append({
                "name": f"Small House #{i}",
                "category": "Residential",
                "subcategory": "Small House"
            })

        num_big = self._rng.randint(5, 10)
        for i in range(1, num_big + 1):
            town_bldgs.append({
                "name": f"Big House #{i}",
                "category": "Residential",
                "subcategory": "Big House"
            })

        # 2. Key: Town Hall and Market Square
        town_bldgs.append({
            "name": "Town Hall",
            "category": "Key",
            "subcategory": "Town Hall"
        })
        town_bldgs.append({
            "name": "Market Square",
            "category": "Key",
            "subcategory": "Market"
        })
        # Every town keeps a post house — the realm's mail moves through it
        # (letters epic M4). Villages make do with the inn's common room.
        town_bldgs.append({
            "name": "Post House",
            "category": "Function",
            "subcategory": "Post House"
        })

        # 3. Function: 10-20 buildings (strictly balanced pools & quotas)
        num_functions = self._rng.randint(10, 20)
        
        military_count = 0
        religious_count = 0
        
        # Build category pools
        shop_pool = [
            ("Blacksmith Forge", "Blacksmith"),
            ("Town Bakery", "Bakery"),
            ("Weaver's Workshop", "Weaver"),
            ("Alchemist Shop", "Alchemist"),
            ("Tavern", "Tavern"),
            ("Tavern", "Tavern"),  # Up to 2 Taverns in Towns
            ("The Cozy Inn", "Inn"),  # Exactly 1 Inn in Towns
            ("Cooperage", "Cooper"),
            ("Carpenter Workshop", "Carpenter"),
            ("Tannery", "Tanner"),
            ("Barber-Surgeon", "Barber-Surgeon")
        ]
        
        utility_pool = [
            ("Storehouse", "Storehouse"),
            ("Storehouse", "Storehouse"),  # Up to 2 Storehouses in Towns
            ("Town Granary", "Granary"),
            ("Town Stables", "Stables"),
            ("Town Stables", "Stables")  # Up to 2 Stables in Towns
        ]
        
        # Environment specific utilities
        if self.has_river or self.has_sea:
            utility_pool.extend([
                ("Wharf & Docks", "Docks"),
                ("Fish Market", "Fish Market"),
                ("Boathouse", "Boathouse")
            ])
            if self.has_river:
                utility_pool.append(("Watermill", "Watermill"))
        elif self.has_plains:
            utility_pool.append(("Town Windmill", "Windmill"))

        if self.has_mountain:
            utility_pool.extend([
                ("Quarry Office", "Stonecutter"),
                ("Stone Masonry Yard", "Masonry")
            ])
            
        military_pool = [
            ("Town Guardhouse", "Barracks"),
            ("Watchtower", "Watchtower")
        ]
        
        # EVERY TOWN KEEPS A CHURCH, not a chapel (user decision 2026-10-10,
        # Crimes & Punishment: the county town's church is where the county
        # church head sits — see db/clergy_gen.py). The pool used to be Church
        # or Chapel at 50/50, drawn only if the function roll happened to pick
        # "religious" at all. The pool is now the Church alone; the loop below
        # may still draw it (one `self._rng.choice` per function slot, as ever, so
        # the stream is unchanged) and the guarantee after the loop appends it
        # when the roll never did.
        religious_pool = [
            (self._holy_name("Church"), "Church"),
        ]

        # Shuffle pools to ensure random selections
        self._rng.shuffle(shop_pool)
        self._rng.shuffle(utility_pool)
        self._rng.shuffle(military_pool)
        self._rng.shuffle(religious_pool)

        type_counts = {}
        for _ in range(num_functions):
            # Select pool dynamically based on strict quotas (Max 1 military, Max 1 religious)
            available_pools = []
            
            # Shops & utilities are always open to draw from
            if shop_pool:
                available_pools.append("shop")
            if utility_pool:
                available_pools.append("utility")
                
            if military_count < 1 and military_pool:
                available_pools.append("military")
            if religious_count < 1 and religious_pool:
                available_pools.append("religious")
                
            if not available_pools:
                break
                
            chosen_category = self._rng.choice(available_pools)
            
            if chosen_category == "shop":
                if not shop_pool:
                    shop_pool = [
                        ("Blacksmith Forge", "Blacksmith"),
                        ("Town Bakery", "Bakery"),
                        ("Weaver's Workshop", "Weaver"),
                        ("Carpenter Workshop", "Carpenter")
                    ]
                    self._rng.shuffle(shop_pool)
                name_base, subcat = shop_pool.pop()
            elif chosen_category == "utility":
                if not utility_pool:
                    utility_pool = [
                        ("Storehouse", "Storehouse"),
                        ("Town Granary", "Granary")
                    ]
                    self._rng.shuffle(utility_pool)
                name_base, subcat = utility_pool.pop()
            elif chosen_category == "military":
                name_base, subcat = military_pool.pop()
                military_count += 1
            else:
                name_base, subcat = religious_pool.pop()
                religious_count += 1

            type_counts[name_base] = type_counts.get(name_base, 0) + 1
            count = type_counts[name_base]
            suffix = f" #{count}" if count > 1 else ""
            
            town_bldgs.append({
                "name": f"{name_base}{suffix}",
                "category": "Function",
                "subcategory": subcat
            })

        # The guarantee (user decision 2026-10-10): no town is without its Church.
        if religious_count < 1:
            town_bldgs.append({
                "name": self._holy_name("Church"),
                "category": "Function",
                "subcategory": "Church"
            })

        # (The coastal Docks guarantee is ensure_docks, applied LAST - after this tailor - by
        # generate_buildings or by the raise; see there for why the order is the structure ids.)

        # Every town keeps a tailor (Living Towns, buying clothes): cut garments off the peg and
        # made to measure. Guaranteed after the draws, not pooled: the pool leaves about half the
        # towns without one, and this adds no draw to the stream above.
        town_bldgs.append({
            "name": "Tailor Shop",
            "category": "Function",
            "subcategory": "Tailor"
        })

        return town_bldgs

    def _generate_city(self):
        city_bldgs = []

        # 1. Residential: 100-250 small houses, 10-30 big houses
        num_small = self._rng.randint(100, 250)
        for i in range(1, num_small + 1):
            city_bldgs.append({
                "name": f"Small House #{i}",
                "category": "Residential",
                "subcategory": "Small House"
            })

        num_big = self._rng.randint(10, 30)
        for i in range(1, num_big + 1):
            city_bldgs.append({
                "name": f"Big House #{i}",
                "category": "Residential",
                "subcategory": "Big House"
            })

        # 2. Key: Pick 3 to 5 key buildings (Cathedral, City Hall, Grand Market, Guildhall, Academy, Great Tavern)
        key_pool = [
            ("City Hall", "City Hall"),
            ("Grand Market", "Market"),
            (self._holy_name("Cathedral"), "Cathedral"),
            ("Great Merchant Guildhall", "Guildhall"),
            ("Academy of Sciences", "Academy"),
            ("Great Tavern", "Tavern")  # One Great Tavern as a potential Key building!
        ]
        
        num_keys = self._rng.randint(3, 5)
        selected_keys = self._rng.sample(key_pool, num_keys)
        # EVERY CITY HAS A CATHEDRAL (user decision 2026-10-10, Crimes &
        # Punishment: the city's bishop sits there — db/clergy_gen.py). The
        # sample above left 16-50% of cities without one. When it missed, the
        # last pick (the sample is in random order, so it is an unbiased one)
        # gives its place to the Cathedral: same draws, same key count, no new
        # randomness.
        if not any(subcat == "Cathedral" for _n, subcat in selected_keys):
            selected_keys[-1] = (self._holy_name("Cathedral"), "Cathedral")

        # EVERY CITY HAS A GUILDHALL (Living Towns, db/city_life.py: the guild masters sit there once
        # a week). The sample above left a third of cities without one. It takes the place of the
        # last Academy or Great Tavern drawn (the key count stays 3-5, the City Hall, the Market and
        # the Cathedral stay); with neither drawn there is room for it as a fourth or fifth key. No
        # draw is added.
        if not any(subcat == "Guildhall" for _n, subcat in selected_keys):
            gh = ("Great Merchant Guildhall", "Guildhall")
            spare = [i for i, (_n, subcat) in enumerate(selected_keys) if subcat in ("Academy", "Tavern")]
            if spare:
                selected_keys[spare[-1]] = gh
            elif len(selected_keys) < 5:
                selected_keys.append(gh)
        for name, subcat in selected_keys:
            city_bldgs.append({
                "name": name,
                "category": "Key",
                "subcategory": subcat
            })

        # Every city keeps a post house (letters epic M4).
        city_bldgs.append({
            "name": "City Post House",
            "category": "Function",
            "subcategory": "Post House"
        })

        # 3. Function: 30-60 buildings (strictly controlled religious & military counts)
        num_functions = self._rng.randint(30, 60)
        
        military_count = 0
        religious_count = 0
        
        shop_pool = [
            ("Blacksmith Forge", "Blacksmith"),
            ("Bakery", "Bakery"),
            ("Weaver Guild Shop", "Weaver"),
            ("Alchemist Laboratory", "Alchemist"),
            ("Simple Tavern", "Tavern"),
            ("Simple Tavern", "Tavern"),
            ("Simple Tavern", "Tavern"),
            ("Simple Tavern", "Tavern"),
            ("Simple Tavern", "Tavern"),  # Up to 5 Simple Taverns in Cities
            ("Merchant's Inn", "Inn"),
            ("Merchant's Inn", "Inn"),
            ("Merchant's Inn", "Inn"),
            ("Merchant's Inn", "Inn"),  # Up to 4 Inns in Cities
            ("Cooperage", "Cooper"),
            ("Carpenter Workshop", "Carpenter"),
            ("Tannery Yard", "Tanner"),
            ("Barber-Surgeon Clinic", "Barber-Surgeon"),
            ("Jeweler Atelier", "Jeweler"),
            ("Scribe & Cartographer Office", "Scribe"),
            ("Fletcher & Bowyer Shop", "Fletcher"),
            ("Glassblower Workshop", "Glassblower"),
            ("Potter Studio", "Potter"),
            ("Brewery & Distillery", "Brewery")
        ]
        
        utility_pool = [
            ("Merchant Bank", "Bank"),
            ("City Storehouse", "Storehouse"),
            ("City Storehouse", "Storehouse"),
            ("City Storehouse", "Storehouse"),
            ("City Storehouse", "Storehouse"),  # Up to 4 Storehouses in Cities
            ("City Stables", "Stables"),
            ("City Stables", "Stables"),
            ("City Stables", "Stables"),  # Up to 3 Stables in Cities
            ("Great Granary", "Granary"),
            ("Central Wellhouse", "Wellhouse"),
            ("Public Bathhouse", "Bathhouse"),
            ("City Infirmary", "Infirmary"),
            ("Poorhouse", "Poorhouse"),
            ("City Prison", "Prison")
        ]
        
        # Environmental adjustments
        if self.has_river or self.has_sea:
            utility_pool.extend([
                ("City Docks & Wharf", "Docks"),
                ("Port Authority Office", "Port Authority"),
                ("Customs House", "Customs House"),
                ("Grand Fish Market", "Fish Market")
            ])
            if self.has_river:
                utility_pool.append(("River Dockyard", "Dockyard"))
            else:
                utility_pool.append(("Coastal Dockyard", "Dockyard"))
                utility_pool.append(("Harbor Lighthouse", "Lighthouse"))
                
        if self.has_mountain:
            utility_pool.extend([
                ("Masonry Guild Yard", "Masonry"),
                ("Stonecutter Yard", "Stonecutter")
            ])
            
        military_pool = [
            ("City Barracks", "Barracks"),
            ("North City Gatehouse", "Gatehouse"),
            ("South City Gatehouse", "Gatehouse"),
            ("Military Stables", "Stables"),
            ("City Armory", "Armory"),
            ("Archery & Training Yard", "Barracks"),
            ("Wall Watchtower", "Watchtower")
        ]
        
        religious_pool = [
            (self._holy_name("Church"), "Church"),
            (self._dedicated_name("Chapel"), "Chapel"),
            (self._holy_name("Monastery"), "Monastery"),
            (self._holy_name("Shrine"), "Shrine")
        ]

        # Shuffle pools to ensure variety
        self._rng.shuffle(shop_pool)
        self._rng.shuffle(utility_pool)
        self._rng.shuffle(military_pool)
        self._rng.shuffle(religious_pool)

        type_counts = {}
        for _ in range(num_functions):
            available_pools = []
            
            # Shops & utilities are always open to draw from (duplicating if original pool exhausted)
            if shop_pool:
                available_pools.append("shop")
            if utility_pool:
                available_pools.append("utility")
                
            if military_count < 3 and military_pool:
                available_pools.append("military")
            if religious_count < 3 and religious_pool:
                available_pools.append("religious")
                
            if not available_pools:
                break
                
            chosen_category = self._rng.choice(available_pools)
            
            if chosen_category == "shop":
                # If we empty the unique pool, recycle the first popped items
                if not shop_pool:
                    shop_pool = [
                        ("Blacksmith Forge", "Blacksmith"),
                        ("Bakery", "Bakery"),
                        ("Weaver Guild Shop", "Weaver"),
                        ("Carpenter Workshop", "Carpenter"),
                        ("Tannery Yard", "Tanner"),
                        ("Barber-Surgeon Clinic", "Barber-Surgeon"),
                        ("Potter Studio", "Potter")
                    ]
                    self._rng.shuffle(shop_pool)
                name_base, subcat = shop_pool.pop()
            elif chosen_category == "utility":
                if not utility_pool:
                    utility_pool = [
                        ("Central Wellhouse", "Wellhouse"),
                        ("City Storehouse", "Storehouse")
                    ]
                    self._rng.shuffle(utility_pool)
                name_base, subcat = utility_pool.pop()
            elif chosen_category == "military":
                name_base, subcat = military_pool.pop()
                military_count += 1
            else:
                name_base, subcat = religious_pool.pop()
                religious_count += 1

            type_counts[name_base] = type_counts.get(name_base, 0) + 1
            count = type_counts[name_base]
            suffix = f" #{count}" if count > 1 else ""
            
            city_bldgs.append({
                "name": f"{name_base}{suffix}",
                "category": "Function",
                "subcategory": subcat
            })

        # (The coastal City's Docks is ensure_docks, applied LAST - after the shops below.)

        # Every city keeps a tailor, a draper and a mercer (Living Towns, buying clothes): the
        # finest cloth is made to measure here. Guaranteed after the draws (no draw added).
        for shop_name, shop_sub in (("Tailor Shop", "Tailor"), ("Draper's Shop", "Draper"),
                                    ("Mercer's Shop", "Mercer")):
            city_bldgs.append({
                "name": shop_name,
                "category": "Function",
                "subcategory": shop_sub
            })

        return city_bldgs
