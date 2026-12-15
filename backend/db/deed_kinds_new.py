"""New deed kinds for the Past as Deeds epic (plan ~/.claude/plans/past-as-deeds.md, 4a).

DATA ONLY. deed_catalog.py folds these into CATALOG as KindSpecs; nothing here
mints anything. Every field is read by a later phase:

  family     — grouping; the families below are new except statecraft/witness.
  roles      — INVOLVED_IN roles this kind uses, first = the deed's actor.
  publicity  — who learns it by default, at world-gen (Annals) and live:
                 public  : everyone present + the household + (county-scale kinds) the county
                 private : the parties' close kin + their household
                 secret  : the parties + any rolled/named knowers only
  salience   — 0-10, how memorable the deed is to a PARTY. Drives the core memory lane
               (>= 8 never fades), the deed ranker and hygiene. Bystanders weigh it by
               ROLE_WEIGHT below.
  stations   — which station bands may be the ACTOR ('noble','gentle','common','clergy');
               empty = any. annals.station_band resolves a soul's band (plan R4).
  span       — 'instant' | 'hours' | 'ongoing' (ongoing kinds close with an end deed).
  when       — 'gen' (Annals only), 'live' (play only), 'both'.
  line       — the record-line template rendered at read time (plan 4e). Placeholders
               are ROLE names and {year}/{place}/{what}/{n}; the renderer names souls
               through deeds.viewer_namer and writes "you" for the reader. Narration,
               not a soul's voice (the no-canned-voice rule is about spoken lines).
  shame      — counts as shameful (secret-capable, infamy) — the catalogue, not
               origin, decides this for annals deeds (R2).
  regard     — LIVE reaction only (the Annals never react, R2):
                 None            : no reaction
                 ('glad', role)  : the named role warms to the actor when they learn it
                 ('grief', role) : the named role cools toward the actor
  words      — topic-recall stems (prefix-matched, plan R29).
  particulars— per-station noun phrases the Annals deal into Deed.facts
               (memory law: dealt strings must be NOUN PHRASES, never sentences).

A NEW KIND ALSO NEEDS ITS VIRTUE ENTRY in db/virtues.py DEED_VIRTUES — the value
poles it shows / betrays, which is how witnesses' ESTEEM of the actor moves —
or esteem_probe fails. See AGENTS.md, "the VIRTUE AXIS".
"""

ROLE_WEIGHT = {  # salience multiplier for someone who was only there
    "guest": 0.35, "mourner": 0.5, "companion": 0.5, "attendee": 0.3,
    "officiant": 0.3, "witness": 0.4, "sufferer": 1.0,
}

NEW_KINDS = {
    # ---- life -------------------------------------------------------------
    "birth": dict(family="life", roles=("mother", "father", "child"), publicity="public",
                  salience=7, span="instant", when="both", line="{year} · {child} born to {mother} · {father} the father",
                  regard=None, words=("born", "birth", "babe", "deliver")),
    "stillbirth": dict(family="life", roles=("mother", "father"), publicity="private",
                       salience=9, span="instant", when="both",
                       line="{year} · {mother} bore a child still · {father} the father",
                       regard=None,
                       words=("still", "lost", "babe", "grave", "born")),
    "miscarriage": dict(family="life", roles=("mother", "father"), publicity="private",
                        salience=8, span="instant", when="both",
                        line="{year} · {mother} lost a child unborn · {father} the father",
                        regard=None,
                        words=("lost", "child", "unborn", "womb")),
    "death_natural": dict(family="life", roles=("deceased",), publicity="public", salience=8,
                          span="instant", when="both", line="{year} · {deceased} died ({what})",
                          regard=None, words=("died", "death", "dead", "grave")),
    "death_childbirth": dict(family="life", roles=("deceased", "child"), publicity="public",
                             salience=9, span="instant", when="both",
                             line="{year} · {deceased} died in childbed", regard=None,
                             words=("died", "childbed", "birth", "death")),
    "death_war": dict(family="life", roles=("deceased",), publicity="public", salience=8,
                      span="instant", when="both", line="{year} · {deceased} fell in battle · {place}",
                      regard=None, words=("fell", "battle", "killed", "war")),
    "illness_survived": dict(family="life", roles=("sufferer",), publicity="private", salience=5,
                             span="instant", when="gen", line="{year} · {sufferer} survived {what}",
                             regard=None, words=("fever", "ill", "sick", "pox"),
                             particulars={"": ("the sweating fever", "the spotted pox",
                                               "a winter lung-fever", "the bloody flux")}),
    # ---- bond -------------------------------------------------------------
    "betrothal": dict(family="bond", roles=("groom", "bride"), publicity="public", salience=5,
                      span="instant", when="both", line="{year} · {groom} betrothed to {bride}",
                      regard=None, words=("betroth", "promise", "match")),
    "wedding": dict(family="bond", roles=("groom", "bride", "officiant", "guest"),
                    publicity="public", salience=9, span="hours", when="both",
                    line="{year} · {groom} wed {bride} · {place} · {n} guests",
                    regard=None, words=("wed", "wedding", "marri", "bride", "groom")),
    "betrothal_broken": dict(family="bond", roles=("jilter", "jilted"), publicity="public",
                             salience=7, span="instant", when="both",
                             line="{year} · {jilter} broke the match with {jilted}",
                             regard=("grief", "jilted"), words=("jilt", "broke", "match", "betroth")),
    # deed reactions P3: a soul begs THEIR OWN ruler against a match being
    # made for them (or for their child under eighteen); the ruler's answer -
    # held_firm / relented / bargained - is its fact (db/contracts.py)
    "appeal": dict(family="bond", roles=("appellant", "ruler"), publicity="private",
                   salience=8, span="instant", when="live",
                   line="{year} · {appellant} appealed to {ruler} against a match ({what})",
                   regard=None, words=("appeal", "begged", "plead", "match", "betroth")),
    "widowed": dict(family="bond", roles=("widow", "deceased"), publicity="public", salience=8,
                    span="instant", when="both", line="{year} · {widow} widowed by {deceased}'s death",
                    regard=None, words=("widow", "husband", "wife")),
    "concubine_taken": dict(family="bond", roles=("lord", "concubine"), publicity="private",
                            salience=7, span="ongoing", when="both",
                            line="{year} · {lord} took {concubine} as a concubine",
                            regard=None, words=("concubine", "consort")),
    # MARRIAGE UNDER STRAIN P1 (db/marriage_end.py): the five ways a bond is ended in play. The
    # actor is the one who ended it; `jilted` is the other half, cast off (or, for khul', the husband
    # a wife freed herself from). A marriage ended is known: public, not a secret.
    "divorce": dict(family="bond", roles=("jilter", "jilted"), publicity="public", salience=7,
                    span="instant", when="live",
                    line="{year} · {jilter} divorced {jilted} || {year} · {jilter} divorced a spouse",
                    regard=None, words=("divorce", "divorced", "get", "put away", "marriage")),
    "repudiation": dict(family="bond", roles=("jilter", "jilted"), publicity="public", salience=7,
                        span="instant", when="live",
                        line="{year} · {jilter} repudiated {jilted} || {year} · {jilter} repudiated a wife",
                        regard=None, words=("repudiate", "repudiated", "talaq", "wife", "marriage")),
    "annulment": dict(family="bond", roles=("jilter", "jilted"), publicity="public", salience=7,
                      span="instant", when="live",
                      line="{year} · the marriage of {jilter} and {jilted} was annulled by the holy house "
                           "|| {year} · {jilter}'s marriage was annulled by the holy house",
                      regard=None, words=("annul", "annulled", "church", "marriage")),
    "khul": dict(family="bond", roles=("jilter", "jilted"), publicity="public", salience=7,
                 span="instant", when="live",
                 line="{year} · {jilter} freed herself from {jilted} by khul' || {year} · {jilter} freed herself from her husband by khul'",
                 regard=None, words=("khul", "freed", "husband", "marriage")),
    "concubine_put_aside": dict(family="bond", roles=("jilter", "jilted"), publicity="private", salience=6,
                                span="instant", when="live",
                                line="{year} · {jilter} put {jilted} aside || {year} · {jilter} put a concubine aside",
                                regard=None, words=("concubine", "put aside", "dismissed", "consort")),
    "affair_ended": dict(family="intimacy", roles=("partner", "partner"), publicity="secret",
                         salience=5, span="instant", when="live", shame=True,
                         line="{year} · the affair ended", regard=None, words=("ended", "parted")),
    # ---- rite -------------------------------------------------------------
    "funeral": dict(family="rite", roles=("deceased", "chief_mourner", "mourner"),
                    publicity="public", salience=7, span="hours", when="both",
                    line="{year} · {deceased} laid to rest ({what}) · {chief_mourner} chief mourner",
                    regard=None, words=("funeral", "buried", "pyre", "mourn", "grave")),
    "naming": dict(family="rite", roles=("child", "parent", "officiant"), publicity="public",
                   salience=3, span="hours", when="both", line="{year} · {child} named ({what})",
                   regard=None, words=("christen", "baptis", "named", "naming")),
    "knighting": dict(family="rite", roles=("knight", "lord"), publicity="public", salience=8,
                      stations=("noble", "gentle"), span="hours", when="both",
                      line="{year} · {knight} knighted by {lord}", regard=("glad", "knight"),
                      words=("knight", "dubb", "spur")),
    "vows": dict(family="rite", roles=("vowed",), publicity="public", salience=8,
                 stations=("clergy",), span="hours", when="both",
                 line="{year} · {vowed} took holy vows", regard=None,
                 words=("vow", "cloister", "orders")),
    "broken_vow": dict(family="rite", roles=("breaker",), publicity="public", salience=7,
                       span="instant", when="live",
                       line="{year} · {breaker} broke a holy vow ({what}) || {year} · {breaker} broke a holy vow",
                       regard=None, words=("vow", "broke", "pilgrim", "oath", "forswore")),
    # P6 (marriage under strain): a soul professes openly the faith he kept in secret
    # (religion_mechanics.declare_faith). Public: the whole point is that it is known.
    "faith_declared": dict(family="rite", roles=("declarer",), publicity="public", salience=7,
                           span="instant", when="live",
                           line="{year} · {declarer} professed openly a faith long kept hidden || {year} · a faith long kept hidden was professed openly",
                           regard=None, words=("faith", "declared", "profess", "unbelief")),
    # CONVERSION V3: a soul took up another faith openly (religion_mechanics.convert_soul) - asked to
    # by someone, or by his own act. Public: the world re-prices him, so it knows.
    "converted": dict(family="rite", roles=("convert", "persuader"), publicity="public", salience=7,
                      span="instant", when="live",
                      line="{year} · {convert} took up a new faith || {year} · a soul took up a new faith",
                      regard=None, words=("convert", "conversion", "baptis", "new faith", "renounce")),
    # CONVERSION V4b (O3): an atheist ruler seized the church of his counties (faith_spread.seize). Public: the
    # robbed faith's ire is the opinion door and the fervor bump there, so the deed reacts nowhere else.
    "church_seized": dict(family="rite", roles=("seizer",), publicity="public", salience=8,
                          span="instant", when="live",
                          line="{year} · {seizer} seized the holy house's lands || {year} · a ruler seized the holy house's lands",
                          regard=None, words=("seize", "church lands", "plunder", "sacrilege", "confiscat")),
    # LIVING TOWNS WP-S2: the lord's alms at a church, a chapel or a poorhouse
    # (town_services.record_alms_deed, once a day when the day's gifts reach a shilling).
    # Public: the point is that the room saw it. WITNESSED explicitly (deeds.record does no discovery).
    "alms": dict(family="rite", roles=("actor",), publicity="public", salience=4,
                 span="instant", when="live",
                 line="{year} · {actor} gave alms to the poor · {place} || {year} · {actor} gave alms to the poor",
                 regard=None, words=("alms", "charity", "the poor")),
    # LIVING TOWNS P6 (db/public_justice.py): the stocks, the lash or the rope done on a town's
    # green before its people - the judge who doomed it (the lord, the sheriff) is the actor, the
    # condemned the victim. Public: the crowd SAW it (taught explicitly, deeds.record does no
    # discovery) and judges the judge by its own values (virtues.deed_virtues_for reads the doom
    # from the facts). No crime: the law did it.
    "public_punishment": dict(family="statecraft", roles=("actor", "victim"), publicity="public",
                              salience=5, span="instant", when="live",
                              line="{year} · {actor} had {victim} punished on the green · {place} || {year} · {actor} had a soul punished on the green",
                              regard=None, words=("stocks", "pillory", "lash", "flog", "hang",
                                                  "gallows", "green", "punish")),
    # LIVING TOWNS (db/town_rites.py): the lord stood in a church at the hour of a town's wedding, baptism
    # or funeral (record: the lord the actor, the principals 'subject', the family 'host'). Public: the point
    # is that the church saw it. The hosts warm to him by the regard rule; the rest judge by virtues.
    "rite_attended": dict(family="rite", roles=("actor", "subject", "host"), publicity="public",
                          salience=4, span="instant", when="live",
                          line="{year} · {actor} attended a rite of the town · {place} || {year} · {actor} attended a rite of the town",
                          regard=("glad", "host"), words=("wedding", "funeral", "burial", "baptism", "rite", "church")),
    # the lord stood godfather to a child at its baptism (town_rites.settle_godfather): the parent's own
    # answer to his offer. The child is the 'subject', the parents are 'parent'. No kinship edge exists for a
    # godparent and none is made: this deed is the record.
    "godparent": dict(family="rite", roles=("actor", "subject", "parent"), publicity="public",
                      salience=5, span="instant", when="live",
                      line="{year} · {actor} stood godfather to a child at the font · {place} || {year} · {actor} stood godfather to a child",
                      regard=("glad", "parent"), words=("godfather", "godparent", "baptism", "christen", "font")),
    # LIVING TOWNS + DEEDS BOOK P7 (D2): a doom given from the chair of the lord's moot or a town
    # court (town_court.witness_judgement), the souls in the hall as its witnesses. Public. Actor is
    # the judge, victim is the doomed soul; facts carry the reading (mercy / cleared / severe / plain),
    # doom:<key>, crime:<key> and court:keep|town for virtues.deed_virtues_for and deeds.react.
    "judgement": dict(family="rite", roles=("actor", "victim"), publicity="public", salience=5,
                      span="instant", when="live",
                      line="{year} · {actor} sat in judgement on {victim} · {place} || {year} · {actor} sat in judgement · {place} || {year} · {actor} sat in judgement",
                      regard=None, words=("judgement", "judgment", "doom", "court", "justice")),
    # LIVING TOWNS P8 (db/village_life.py): a village's manor court (the hallmote) ruled on a small matter
    # - a boundary, a stray beast, a debt, a petty wrong. The one who presided (the reeve, or the lord
    # when he sat) is the actor, the party ruled against the victim, the one the ruling favoured the
    # 'subject'. Public: the green saw it (taught explicitly, deeds.record does no discovery). No crime.
    "hallmote_ruling": dict(family="statecraft", roles=("actor", "victim", "subject"), publicity="public",
                            salience=3, span="instant", when="live",
                            line="{year} · {actor} ruled against {victim} at the manor court · {place} || {year} · {actor} gave a ruling at the manor court",
                            regard=None, words=("manor", "court", "hallmote", "ruling", "ruled", "reeve",
                                                "boundary", "stray", "debt", "green")),
    "oath_of_fealty": dict(family="rite", roles=("vassal", "lord"), publicity="public", salience=6,
                           stations=("noble", "gentle"), span="hours", when="gen",
                           line="{year} · {vassal} swore fealty to {lord}", regard=None,
                           words=("oath", "fealty", "homage", "swore")),
    "investiture": dict(family="rite", roles=("heir", "deceased"), publicity="public", salience=9,
                        stations=("noble",), span="hours", when="both",
                        line="{year} · {heir} took the seat after {deceased}", regard=None,
                        words=("seat", "inherit", "invest", "succe")),
    # ---- gathering ----------------------------------------------------------
    "feast": dict(family="gathering", roles=("host", "guest"), publicity="public", salience=2,
                  span="hours", when="both", line="{year} · {what} at {host}'s board · {n} guests",
                  regard=None, words=("feast", "board", "christmas", "revel"),
                  particulars={"noble": ("the midwinter court", "a wedding feast", "the spring court",
                                         "a feast for the holy men"),
                               "gentle": ("a harvest supper", "a naming supper"),
                               "common": ("the harvest home", "a May-day dance", "a wake")}),
    "hunt": dict(family="gathering", roles=("host", "companion"), publicity="public", salience=3,
                 stations=("noble", "gentle"), span="hours", when="both",
                 line="{year} · {what} · {host} with {companion} · {how}", regard=None,
                 words=("hunt", "boar", "stag", "hawk", "hound"),
                 particulars={"noble": ("a boar hunt", "a stag hunt", "hawking on the river meadows"),
                              "gentle": ("a hare-coursing", "hawking"),
                              "how": ("the kill", "a fall from the saddle", "a tusk to the thigh",
                                      "nothing taken", "a hound lost")}),
    "tournament": dict(family="gathering", roles=("champion", "contender", "host"),
                       publicity="public", salience=6, stations=("noble", "gentle"),
                       span="hours", when="both",
                       line="{year} · a tourney · {place} · {champion} took the prize", regard=None,
                       words=("tourn", "joust", "melee", "lance")),
    "fair": dict(family="gathering", roles=("attendee",), publicity="public", salience=2,
                 stations=("common",), span="hours", when="gen",
                 line="{year} · {attendee} went to {what} at {place} || {year} · {attendee} went to {what} || {year} · {what}",
                 regard=None, words=("fair", "market", "hiring"),
                 particulars={"common": ("the hiring fair", "the wool fair", "the Michaelmas fair")}),
    "pilgrimage": dict(family="gathering", roles=("pilgrim",), publicity="public", salience=6,
                       span="ongoing", when="both", line="{year} · {pilgrim} went on pilgrimage to {what}",
                       regard=None, words=("pilgrim", "shrine", "relic"),
                       particulars={"": ("a holy shrine", "the great holy house", "a holy well")}),
    # ---- service ------------------------------------------------------------
    "life_saved": dict(family="service", roles=("saviour", "saved"), publicity="public",
                       salience=8, span="instant", when="both",
                       line="{year} · {saviour} saved {saved}'s life ({what})", regard=("glad", "saved"),
                       words=("saved", "rescue", "life"),
                       particulars={"": ("from the river", "from a boar", "from a burning byre",
                                         "on the road from robbers", "from a fall through ice")}),
    "battle_fought": dict(family="service", roles=("soldier", "lord"), publicity="public",
                          salience=7, span="hours", when="both",
                          line="{year} · {soldier} fought under {lord} · {place}", regard=None,
                          words=("battle", "fought", "war", "host")),
    "ransom_paid": dict(family="service", roles=("payer", "captive"), publicity="public",
                        salience=6, span="instant", when="both",
                        line="{year} · {payer} ransomed {captive}", regard=("glad", "captive"),
                        words=("ransom", "captive")),
    # ---- feudal dues and service (economy rebalance) ----------------------
    "relief_paid": dict(family="statecraft", roles=("heir", "liege"), publicity="public",
                        salience=4, span="instant", when="live",
                        line="{year} · {heir} paid {liege} the relief on an inheritance ({what})",
                        regard=None, words=("relief", "inherit", "heir")),
    "relief_forgiven": dict(family="statecraft", roles=("liege", "heir"), publicity="private",
                            salience=6, span="instant", when="live",
                            line="{year} · {liege} forgave {heir} the relief on an inheritance",
                            regard=("glad", "heir"),
                            words=("relief", "forgave", "forgive", "inherit")),
    "aid_asked": dict(family="statecraft", roles=("lord",), publicity="public",
                      salience=4, span="instant", when="live",
                      line="{year} · {lord} asked the customary aid ({what})",
                      regard=None, words=("aid", "asked", "customary")),
    "subsidy_levied": dict(family="statecraft", roles=("king",), publicity="public",
                           salience=6, span="instant", when="live",
                           line="{year} · {king} levied a subsidy on the realm ({what})",
                           regard=None, words=("subsidy", "levy", "fifteenth", "tax")),
    "left_service": dict(family="statecraft", roles=("servant", "lord"), publicity="private",
                         salience=5, span="instant", when="live",
                         line="{year} · {servant} left {lord}'s service ({what})",
                         regard=None, words=("left", "service", "unpaid", "quit")),
    "debt_forgiven": dict(family="service", roles=("lender", "debtor"), publicity="private",
                          salience=5, span="instant", when="both",
                          line="{year} · {lender} forgave {debtor} a debt", regard=("glad", "debtor"),
                          words=("debt", "forgave", "owed")),
    "favour": dict(family="service", roles=("giver", "receiver"), publicity="private", salience=4,
                   span="instant", when="gen", line="{year} · {giver} did {receiver} a kindness ({what})",
                   regard=("glad", "receiver"), words=("favour", "kind", "help"),
                   particulars={"": ("a word to the lord", "a loan in a lean year", "a sickbed watched",
                                     "a horse lent")}),
    "fosterage": dict(family="service", roles=("ward", "foster_parent"), publicity="public",
                      salience=7, stations=("noble", "gentle"), span="ongoing", when="both",
                      line="{year} · {ward} fostered with {foster_parent}", regard=("glad", "ward"),
                      words=("foster", "ward", "raised")),
    "apprenticeship": dict(family="service", roles=("apprentice", "master"), publicity="public",
                           salience=5, stations=("common",), span="ongoing", when="gen",
                           line="{year} · {apprentice} bound apprentice to {master}", regard=None,
                           words=("apprent", "master", "trade")),
    "squire_service": dict(family="service", roles=("squire", "knight"), publicity="public",
                           salience=6, stations=("noble", "gentle"), span="ongoing", when="both",
                           line="{year} · {squire} squired for {knight}", regard=None,
                           words=("squire", "served")),
    "office_granted": dict(family="service", roles=("officer", "lord"), publicity="public",
                           salience=6, span="instant", when="both",
                           line="{year} · {lord} made {officer} {what}", regard=("glad", "officer"),
                           words=("office", "appoint", "steward", "marshal")),
    "slight": dict(family="service", roles=("offender", "offended"), publicity="public",
                   salience=5, span="instant", when="both",
                   line="{year} · {offender} shamed {offended} ({what})", regard=("grief", "offended"),
                   words=("shame", "insult", "slight", "mock"),
                   particulars={"": ("before the hall at a feast", "over a seat at table",
                                     "over a horse sold lame", "with a jest about their mother",
                                     "over a boundary stone")}),
    # ---- calamity (county-scale: every soul of the county alive then knows) --
    "calamity": dict(family="calamity", roles=("sufferer",), publicity="public", salience=6,
                     span="ongoing", when="gen", line="{year} · {what} · {place}", regard=None,
                     words=("fire", "fever", "famine", "flood", "raid", "hunger"),
                     particulars={"": ("the great fire", "the sweating fever", "the hungry year",
                                       "the floods", "a raid by outlaws", "the murrain")}),
    # ---- witness ------------------------------------------------------------
    "complicity": dict(family="witness", roles=("abettor", "beneficiary"), publicity="secret",
                       salience=6, span="ongoing", when="live", shame=True,
                       line="{year} · {abettor} keeps {beneficiary}'s secret",
                       regard=("glad", "beneficiary"), words=("secret", "kept", "silence")),
    "self_pleasure": dict(family="lust", roles=("actor",), publicity="secret", salience=3,
                          span="instant", when="live", shame=True,
                          line="{year} · {actor} seen at a private pleasure", regard=None,
                          words=("alone", "pleasur")),
    # ---- invented days (recollection warmth D2, 2026-10-20) ------------------
    # Minted by edge_memory_engine.mint_day_deed from stage 1's `the_day` when a
    # pair's DAY was dealt from a table rather than found in the record. Private,
    # salience 4, never reacted to; {what} is a short noun phrase of the day.
    "lesson": dict(family="service", roles=("actor", "other"), publicity="private", salience=4,
                   span="instant", when="gen", line="{year} · {actor} taught {other} ({what})",
                   regard=None, words=("taught", "teach", "lesson", "learn")),
    "help_given": dict(family="service", roles=("actor", "other"), publicity="private", salience=4,
                       span="instant", when="gen", line="{year} · {actor} stood by {other} ({what})",
                       regard=None, words=("help", "stood", "aid")),
    "quarrel_mended": dict(family="service", roles=("actor", "other"), publicity="private",
                           salience=4, span="instant", when="gen",
                           line="{year} · {actor} made it up with {other} after a quarrel ({what})",
                           regard=None, words=("quarrel", "mend", "peace")),
    "nursed": dict(family="service", roles=("actor", "other"), publicity="private", salience=4,
                   span="instant", when="gen", line="{year} · {actor} nursed {other} through sickness ({what})",
                   regard=None, words=("nurse", "sick", "fever", "bedside")),
    "journey_together": dict(family="gathering", roles=("actor", "other"), publicity="private",
                             salience=4, span="instant", when="gen",
                             line="{year} · {actor} and {other} made a journey together ({what})",
                             regard=None, words=("journey", "road", "travel")),
    "kept_secret": dict(family="service", roles=("actor", "other"), publicity="private",
                        salience=4, span="instant", when="gen",
                        line="{year} · {actor} and {other} kept a secret between them ({what})",
                        regard=None, words=("secret", "kept", "silence")),
    # ---- drama arcs: the colour past (plan drama-arcs-and-secrets, Stage C) ----
    # Minted by annals.py's colour pass for FULL adult souls, with a full or thin
    # partner. All gen-only, private, never reacted to (R2). Roles are the pair as
    # one deed names them: the first is whoever the Annals dealt the arc to, the
    # second the other soul; every line reads the same from either seat.
    # The romance kinds fall only in years when NEITHER party was married (the
    # adultery law); the arc kinds change no bond edge, they only record it.
    "courtship_ended": dict(family="bond", roles=("actor", "other"), publicity="private",
                            salience=6, span="instant", when="gen",
                            line="{year} · {actor} and {other} parted after a courtship",
                            regard=None, words=("courtship", "courted", "sweetheart", "parted")),
    # LIVE too since deed reactions P3: a bed between two with no lover tie
    # whose one-night matter ends without them becoming lovers (contracts.py)
    "one_night": dict(family="bond", roles=("actor", "other"), publicity="private",
                      salience=5, span="instant", when="both",
                      line="{year} · {actor} and {other} shared a night",
                      regard=None, words=("night", "bed", "lover")),
    "friendship_begun": dict(family="service", roles=("actor", "other"), publicity="private",
                             salience=5, span="instant", when="both",
                             line="{year} · {actor} and {other} became friends",
                             regard=None, words=("friend", "befriend", "friendship")),
    # The day two became lovers: SECRET, the pair alone know it (bf1031). Minted
    # at the forge (annals _Drama.deal_origins) and live (lovers.bind ->
    # life_deeds.bond_begun); never the gossip lane, never a crime by itself.
    "lovers_begun": dict(family="bond", roles=("actor", "other"), publicity="secret",
                         salience=6, span="instant", when="both",
                         line="{year} · {actor} and {other} became lovers",
                         regard=None, words=("lover", "lovers", "beloved", "romance")),
    "falling_out": dict(family="service", roles=("actor", "other"), publicity="private",
                        salience=7, span="instant", when="gen",
                        line="{year} · {actor} and {other} fell out ({what})",
                        regard=None, words=("fell out", "quarrel", "rival", "friend")),
    "rivalry_begun": dict(family="service", roles=("actor", "other"), publicity="private",
                          salience=6, span="instant", when="both",
                          line="{year} · {actor} and {other} became rivals ({what})",
                          regard=None, words=("rival", "rivalry", "quarrel", "enemy")),
    "reconciled": dict(family="service", roles=("actor", "other"), publicity="private",
                       salience=7, span="instant", when="gen",
                       line="{year} · {actor} and {other} made peace and became friends",
                       regard=None, words=("peace", "reconcil", "friend", "rival")),
    # ---- statecraft additions ----------------------------------------------
    "title_transfer": dict(family="statecraft", roles=("receiver", "loser"), publicity="public",
                           salience=8, span="instant", when="live",
                           line="{year} · {what} passed from {loser} to {receiver}", regard=None,
                           words=("title", "seat", "county")),
    "succession": dict(family="statecraft", roles=("heir", "deceased"), publicity="public",
                       salience=9, span="instant", when="live",
                       line="{year} · {heir} succeeded {deceased}", regard=None,
                       words=("succe", "heir", "inherit")),
    "alliance_formed": dict(family="statecraft", roles=("ruler", "ruler"), publicity="public",
                            salience=5, span="ongoing", when="live",
                            line="{year} · alliance sworn between the houses", regard=None,
                            words=("alliance", "ally")),
    "alliance_broken": dict(family="statecraft", roles=("breaker", "broken"), publicity="public",
                            salience=6, span="instant", when="live",
                            line="{year} · {breaker} broke the alliance ({what})",
                            regard=("grief", "broken"), words=("alliance", "betray", "broke")),
    # ---- feasts by tier (scarcity P4, db/feasts.py) -------------------------
    # The customary tier is the old `feast`; these are the other three and the feast held
    # while a demesne county starves. Live only (the Annals never mint them); each carries
    # its tier in the facts and is judged through virtues.DEED_VIRTUES like any deed.
    "feast_modest": dict(family="gathering", roles=("host", "guest"), publicity="public",
                         salience=2, span="hours", when="live",
                         line="{year} · {what} at {host}'s board · {n} guests", regard=None,
                         words=("feast", "board", "supper", "plain")),
    "feast_grand": dict(family="gathering", roles=("host", "guest"), publicity="public",
                        salience=3, span="hours", when="live",
                        line="{year} · {what} at {host}'s board · {n} guests", regard=None,
                        words=("feast", "board", "great", "revel")),
    "feast_lavish": dict(family="gathering", roles=("host", "guest"), publicity="public",
                         salience=4, span="hours", when="live",
                         line="{year} · {what} at {host}'s board · {n} guests", regard=None,
                         words=("feast", "board", "lavish", "revel")),
    "feast_in_dearth": dict(family="gathering", roles=("host", "guest"), publicity="public",
                            salience=5, span="hours", when="live",
                            line="{year} · {what} at {host}'s board in a hungry year · {n} guests",
                            regard=None, words=("feast", "board", "dearth", "famine", "hungry")),
    # ---- maritime wrecking (Epic 3 W1B, db/maritime_pois.py) ---------------
    # Intentionally dousing a lighthouse lamp to wreck ships: secret, shameful,
    # secular theft-class (case=False keeps CASE_KINDS['theft'] frozen).
    "wrecking": dict(family="theft", crime_key="theft", case=False,
                     roles=("actor",), publicity="secret", salience=8,
                     span="instant", when="live", shame=True,
                     line="{year} · {actor} doused a lighthouse lamp to lure ships onto the rocks · {place} "
                          "|| {year} · {actor} doused a lighthouse lamp to wreck passing ships",
                     regard=None, words=("wreck", "wrecking", "lighthouse", "lamp", "doused", "lantern")),
    # ---- dungeon living cells & house arrest --------------------------------
    # Corrupt gaoler taking coin from a captive (case=False keeps CASE_KINDS['bribery'] frozen);
    # house-arrest prisoner breaking their word and fleeing captivity.
    "bribe_taken": dict(family="theft", crime_key="bribery", case=False,
                        roles=("actor", "partner"), publicity="secret", salience=6,
                        span="instant", when="live", shame=True,
                        line="{year} · {actor} took a bribe from {partner} "
                             "|| {year} · {actor} took a bribe from a prisoner",
                        regard=None, words=("bribe", "bribed", "bribery", "gaoler", "coin", "cells", "corrupt")),
    "parole_broken": dict(family="statecraft", crime_key="", case=False,
                          roles=("actor", "victim"), publicity="public", salience=7,
                          span="instant", when="live", shame=True,
                          line="{year} · {actor} broke parole and fled {victim}'s keep "
                               "|| {year} · {actor} broke parole and fled captivity",
                          regard=None, words=("parole", "broke", "fled", "escaped", "oath", "house arrest", "word")),
}
