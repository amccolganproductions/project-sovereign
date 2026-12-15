"""The intro chronicle's FAITH page, written by hand — one bespoke passage per
religion, not by the model.

WHY THIS IS CANNED
------------------
The faith slide is the one page of the chronicle whose content is entirely
KNOWN before anyone plays: it is the catalog entry, in prose. Asking the model
for it bought nothing and cost plenty — the whole FAITH fact block had to ride
into the prompt, several hundred tokens came back out, and what came back was
vaguer than the truth we already held (Rule 6 of the chronicle prompt is three
sentences of pleading for exactly the specificity that is sitting right there in
religion_catalog). Worse, it was a standing invention risk: doctrines, saints
and holy wars the catalog never held.

Every line below is TRUE TO db/religion_catalog.py — the gods, the clergy
titles, the weekday and hour of the rite, the feasts, the marriage and divorce
rules, the succession law, the funeral rite, the sins. If you change a faith's
doctrine there, change its passage here. faith_slide_probe.py fails the build
if the two drift on anything it can check mechanically.

VOICE
-----
Second person, plain medieval-chronicle register — the same voice the rest of
the chronicle speaks in. Written to be READ, in five movements: who you worship,
how you worship, what marriage and kin mean, what counts as a crime and what
pointedly does not, and the quirks a stranger would notice first.

Blank lines survive to the screen (.intro-body is `white-space: pre-wrap` and
its column scrolls), so the paragraphing here is the paragraphing the player
sees.
"""

# rel_id -> the whole page. Keep the five-movement shape; keep it TRUE.
BODIES = {

    "rel_catholic": """\
Rome holds the keys of Saint Peter, and every altar in your land answers to \
Pope Alexander II. You worship the Holy Trinity and pray to Our Lady alongside \
saints such as Cuthbert and Edmund, with scripture read from the Latin \
Vulgate. A Bishop rules the cathedral, and an Archdeacon holds the county \
church court.

On Sunday morning at the ninth hour the bell calls you to Mass under a tall \
Parish Church spire or inside your Castle Chapel. Every parish priest and \
court chaplain is an unmarried man bound to celibacy. Your year turns from All \
Saints and Christmas to Eastertide and Michaelmas, and showing your face at \
the altar raises your standing with the Church.

The Church allows you one wife or one husband, forbidding concubines and \
cousin marriage. When death parts a couple, the dead are laid in consecrated earth \
and the survivor keeps nine months of mourning before wedding again. Only the \
clergy can unmake a marriage, through a costly annulment. Children take their \
father's faith. Lands pass to your eldest son before a daughter, while women \
sit grudgingly on councils, and baseborn children need clerical legitimation \
to inherit.

An exposed tryst or affair stains your name with the devout, while a secret \
rite brings a church trial and excommunication until you pay heavy penance. \
Yet Rome rewards a generous lord: you can give alms or endow a chapel, then \
ask your chaplain for absolution to ease stress or to bless your banners in \
war. When fervor runs hot, you can call the Peace of God or preach holy war, \
and send your chaplain to convert foreign lands.""",

    "rel_orthodox": """\
Candles burn before painted icons in your churches, and incense hangs beneath \
the dome. You keep the rite of Constantinople, honouring the Holy Trinity and \
praying to the Theotokos alongside Basil and Nicholas. The Ecumenical \
Patriarch leads your church, while a Metropolitan rules the cathedral and a \
Protopresbyter holds the county court.

Every Sunday morning at the ninth hour the chanted liturgy fills the Orthodox \
Church and your castle's Icon Chapel. Your parish priest and Court Priest may \
marry, while bishops are drawn from celibate monks. Pascha and the Nativity \
anchor your year alongside Theophany and the Dormition. After a burial, a \
widowed spouse wears nine months of mourning before wedding again.

You may take one wife or one husband, with no concubines and no cousin \
marriages. Where Rome locks a bad marriage shut, your church lets either \
partner ask the clergy for a divorce at a price in coin and church standing. \
A child is baptized into the father's church, and a firstborn son takes the \
crown ahead of his sisters, yet a lady may govern in her own name and appoint \
women to her council. Baseborn children need church legitimation to inherit.

An exposed affair costs you church favour, and a hidden rite brings a church \
trial and excommunication. Your people view Latin Catholics as straying \
brethren and detest Bogomil heretics. Alms and endowments earn the standing to \
ask your Court Priest for a blessing or absolution when your spirit is weighed \
down, and you can send him out to win neighbouring lands to Constantinople's \
rite.""",

    "rel_sunni": """\
Five times a day the call to prayer rings from the minaret, turning the \
faithful toward Mecca to recite the Qur'an and profess Allah and His Messenger \
Muhammad. The Five Pillars guide your life under the Caliph in Baghdad, while \
a Grand Mufti heads the great mosque and a Qadi sits in judgement over the \
county court.

At noon on Friday the community gathers in the Mosque or your Castle Masjid \
behind the parish Imam or Court Imam, both of whom may wed. Your calendar \
turns on Eid al-Fitr after the fast and the feast of Eid al-Adha, along with \
Ashura. The dead are buried in simple shrouds facing Mecca, and a widowed \
spouse waits out four months of mourning before marrying again.

A man may wed up to four wives and keep up to four concubines, though bringing \
another woman into your household will test the peace of your chambers. A \
husband can end a marriage by repudiation for a share of his coin, whereas a \
wife may part only by annulment. Cousins often wed to keep land in the family, \
and children take their father's faith. Every son stands in the succession, \
whether born to a wife or a concubine, while women do not rule.

Wine is forbidden to the faithful, and drunkenness or greed sours the devout \
against you, as does an exposed affair or a secret rite brought before the \
Qadi. Giving alms to the poor or endowing a mosque earns you piety to ask your \
Imam for comfort or to call a holy war when fervor is high. Christians and \
Jews are tolerated as People of the Book, while your Court Imam can be sent to \
preach Islam in foreign lands.""",

    "rel_jewish": """\
Your people hold no homeland on this map, yet the Law binds your communities \
from town quarter to castle hall. You worship HaShem, the God of Abraham, \
through the Torah and the Talmud, looking to Jerusalem while the Exilarch sits \
in Babylon. A Chief Rabbi heads the great synagogue and an Av Beth Din holds \
the county court.

Devout homes welcome the Sabbath at sundown and gather on Saturday at the \
ninth hour in the Synagogue or your Court Beth Midrash. Your parish Rabbi and \
Court Rabbi are married scholars of the Law, assisted by a Shammash. The year \
moves from Passover in spring to Rosh Hashanah and Yom Kippur in autumn, then \
to the winter lamps of Hanukkah.

You wed one wife or one husband, with no concubines, and cousins may marry. \
When a spouse is laid in the earth, three months of mourning pass before a new \
match is made, and if a living marriage breaks down, either partner may end it \
by a mutual writ of divorce, the get, for a share of their coin. The covenant \
passes through the mother: a Jewish woman's children are born Jewish, while a \
lord who weds a foreign bride sees his children follow her faith. Sons inherit \
before daughters, and women do not rule.

History has taught your people why worship might be hidden behind closed doors, \
so a secret rite is never counted a sin, though an exposed affair or deceit \
disgraces your name. Your communities seek no converts and resist foreign \
preachers. Because Christian and Muslim neighbours count you among the \
tolerated faiths, you can govern mixed counties in peace and ask your Rabbi \
for blessings or absolution.""",

    "rel_norse": """\
Carved posts mark out the sacred ground where you swear on the altar-ring to \
Odin All-Father and red-bearded Thor alongside Freyja and Tyr. No holy book or \
church court governs your conscience; your people keep the runes and the \
blood-bowl of the blót, looking to the High Godi of Uppsala where offerings \
hang in the sacred grove.

As dusk falls on Thursday, Thor's day, at the seventeenth hour, your household \
gathers at the Hof or your Hof Shrine. A parish Godi or a priestess called a \
Gydja leads the rite, and both may wed. You drink to the gods at Yule and \
Sigrblót in spring, then at Miðsumar and the autumn feast of Winter Nights. \
When a warrior falls, the body goes to a funeral pyre and three months pass \
before a widowed partner weds again.

You wed one wife or one husband, yet you may openly keep up to three \
concubines, called frillas, if you can handle the rivalry in your hall. \
Parting from a spouse takes only a public declaration and a small share of \
coin. Cousins may wed, and children follow their father's gods. Sons inherit \
before daughters, with a frilla's children sharing in the succession, and \
women may rule in their own right.

The gods care nothing for bedchamber secrets, so a tryst or an affair brings \
no religious shame; only hiding a secret rite offends the altar, while \
cowardice ruins your standing. When you want the gods at your back, you can \
pay for an animal blót, and at the greatest offerings they take a man: \
sacrificing a thrall or prisoner wins high piety and fills witnesses with \
dread, though compassionate souls will resent you.""",

    "rel_tengri": """\
Above your saddle stretches Tengri, the Eternal Blue Sky, and beneath your \
hooves lies Umay, the earth-mother. Your people keep no written scripture and \
no church courts; they read omens in scorched bone and look to sacred Ötüken \
and the Great Kam of the Khagan.

The Sky keeps no weekly holy day, though riders add stones to ovoo cairns and \
your household meets at the tenth hour at an Ovoo or your Sky Alcove. A parish \
Kam or a female shaman called an Udagan beats the drum to carry prayers aloft, \
and both may wed. Twice a year the people gather for the Spring Horse Blessing \
and the Autumn Sky Offering. The dead are given to the open air in sky burial, \
and three months pass before the bereaved weds again.

Steppe custom lets a lord take wives without number, along with up to four \
concubines, though a crowded hall breeds jealousy. A husband or wife may end a \
marriage by open word and a small gift of silver, while wedding a cousin is \
taboo. Young riders are raised under their father's sky. Sons inherit ahead of \
daughters, with a concubine's boy in the same line as a wife's, and a woman \
may hold a realm or a council seat as readily as any man.

This faith keeps no ledger of sins: neither a tryst nor a hidden rite costs \
you favour with the Sky, though deceit and cowardice disgrace a ruler while \
honesty and bravery win respect. You can offer beasts under the open sky to \
gain piety and ask your Kam for a blessing. Because Tengrism tolerates every \
religion beneath heaven, you can rule subjects of any faith in peace, even \
when settled neighbours view you as hostile.""",

    "rel_cathar": """\
To your people, this world of flesh and stone was forged by the Demiurge, \
while the God of Light rules the unseen spirit. You read the Gospel of John \
and hope for the consolation of the Perfect, the laying-on of hands that frees \
a soul from matter. The Grand Perfect leads from a hidden conclave, and you \
keep no church courts.

Shutters are drawn on Sunday night at the twentieth hour when the faithful \
meet in a Gathering Hall or your castle's Quiet Room. Men and women stand as \
equals in a celibate clergy: a parish Elder guides the flock, while an ascetic \
Perfect or female Perfecta serves your court. In spring you keep the Fast of \
the Light before the Feast of the Consolation. The dead are buried plainly and \
mourned for three months.

Marriage carries no sacred weight in a world of matter, so while you take one \
wife or one husband and keep no concubines, either partner may end the bond by \
mutual agreement and a modest settlement. Cousins may not wed, and a household \
raises its children in the father's belief. Your firstborn child takes your \
seat whether daughter or son, and women govern realms and sit on councils as \
men's equals. Baseborn children need legitimation to inherit.

Temperance and chastity win respect from the faithful, whereas greed or an \
exposed affair costs you dearly; keeping a rite in secret is never a sin to a \
church born in the shadows. Both Rome and Constantinople hold you anathema and \
haul secret Bogomils before their courts. Yet if you rule openly, you can \
enforce the Light across your counties and send your Perfect to convert \
foreign lands.""",

    "rel_slavic": """\
Wooden idols watch from the oak groves of your land: Perun who throws the \
lightning and Veles of the deep, alongside Mokosh who spins fate and \
four-faced Svantevit. At the sea-cliff sanctuary of Arkona the High Priest of \
Arkona speaks for the gods, and your people keep no written book and no church \
court.

At the seventeenth hour on Thursday, Perun's day, your household gathers at a \
Kapishche or your Idol Alcove. A parish Volkhv or a Mokosh Priestess leads the \
offering, and both may wed. The year turns from midwinter Koliada and spring \
Maslenitsa to the fires of Kupala Night and harvest Dozhinki. The dead go to a \
funeral pyre so their spirits rise with the smoke, and a widowed spouse waits \
three months before wedding again.

Custom allows a lord several wives, up to four, and up to three concubines, \
though every new bond risks jealousy in the hall. If love cools, husband or \
wife may speak their parting aloud and pay a small settlement, and cousins may \
wed. The hearth raises children to honour their father's idols. Oldest sons \
inherit before daughters, with a concubine's children counted among the heirs, \
while a woman may hold a throne or council seat in her own right.

At your hearth a guest is counted sacred, and the gods keep no book of bedroom \
sins: an affair brings no religious shame, whereas hiding a secret rite or \
acting with deceit turns the faithful against you. You can offer beasts to win \
piety, and when the lots fall dark the share is a life: sacrificing a thrall \
or prisoner brings great piety and strikes dread into witnesses, though \
compassionate souls will loathe the deed.""",

    "rel_matriarchal": """\
Everything that wanes returns again: you serve the Moon-Mother in her faces as \
the Silver Maiden and the Waning Crone, while her daughters keep the mysteries \
and men tend the fields. From the Moon Spring the Eldest Sister guides a faith \
that keeps no church courts and lives in pockets across the map.

Night has fallen on Monday at the twenty-first hour when your household \
gathers at the Moon Temple or your Moon Chapel. Women alone wear the robes of \
a parish Priestess or a court High Priestess, and they may wed. Your calendar \
follows the Maiden's Waking and the Great Waxing at midsummer, then the \
Harvest Moon and the Crone's Dark.

A woman takes one husband, with no concubines and no cousin marriages, and the \
groom leaves his kin to join his wife's house while their children take their \
faith and dynasty from their mother. The dead go back to the earth, and a \
widowed spouse keeps three moons of mourning before wedding again; if a living \
match sours, either partner may end it by declaration and a small share of \
coin. Your eldest daughter inherits ahead of every son, and women are required \
to rule while filling most council seats.

Because the line runs through the women, an exposed affair is a grave \
disgrace, and arrogance or wrath costs you the Sisters' favour, while patience \
and compassion win esteem. Your altars take no blood offerings, and your \
communities resist outside preachers. Yet the Moon quietly stirs in \
neighbouring and pagan counties to draw common folk to her light, and you can \
ask your Priestess for absolution or to set daughter-first succession.""",

    "rel_atheism": """\
Look up at the heavens and you see only weather: no god watching from the \
clouds and no saint keeping an account of your soul. You keep no holy city and \
no church court. You begin your rule behind the mask of an outward faith while \
holding your unbelief in secret, playing a quiet game in a world where every \
religion holds an unbeliever anathema.

There is no weekly service or feast day on your calendar, and you build no \
temples or castle chapels. Your only parish figure is a Philosopher, and a \
faith without pulpits sends out no missionaries. While you keep your secret, \
you attend your neighbours' rites as cover so nobody asks why your bench was \
empty. The dead go into the ground without illusions, and a month of mourning \
is enough before the living move on.

You take one spouse and keep no concubines, while cousins may wed and either \
partner can end a marriage by mutual writ. Because the world sees only the \
faith you profess aloud, your children take their father's public religion. \
Titles pass to the oldest son before a daughter, though no priest bars a woman \
from a crown or council seat, and a bastard needs legitimation to inherit.

With no god above you, neither an affair nor a secret rite weighs on your \
conscience, and a cool, sceptical eye serves you better than blind zeal. If \
scandal exposes your secret early, you face a heresy trial. Yet a ruler bold \
enough to drop the mask can declare their unbelief openly and make atheism the \
realm's faith, then seize church purses across their counties to fill their \
chest, braving local unrest and pious neighbours' fury.""",
}


def body_for(rel_id):
    """The faith page for this religion, or None if it has no bespoke passage
    (the caller then falls back to the assembled catalog line)."""
    if not rel_id:
        return None
    try:
        from db import religion_catalog as _rc
        rel_id = _rc.resolve_id(rel_id) or rel_id
    except Exception:
        pass
    return BODIES.get(rel_id)
