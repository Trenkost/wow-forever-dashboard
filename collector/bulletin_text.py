"""Phrasings for the market bulletin (bulletin.py), in four tones.

Each edition gets one tone, picked from its id, and every sentence slot takes a phrasing in that
tone. bulletin.py skips phrasings used in the last ~week of editions (bulletin.json "used"), so
the same words don't come back day after day. Add a line to any list to widen the choice; keep
the placeholders the list already uses:

  {n} item name   {h} house        {p} percent (no sign)   {t} "tripled", "fell 40%" ...
  {c} count       {s} sector       {a} {b} before / after  {g} gold value of the change
  {t2} item link  {o} percent off  {u} usual price          {r} "3 older dips still open"
  {x} hotfix text {i} items moved  {m} {l} per-house moves  {bits} house figures
"""

TONES = ["wire", "desk", "color", "flavor"]
TONE_NAMES = {"wire": "Wire", "desk": "Analyst desk", "color": "Trading floor", "flavor": "Azeroth beat"}

T = {
    # ---------------- headlines ----------------
    "rise": {
        "wire": ["{n} up {p} in {h}", "{n} climbs {p} in {h}", "{n} gains {p} in {h}", "{h}: {n} rises {p}",
                 "{n} advances {p} on {h} auction house", "{n} higher by {p} in {h}"],
        "desk": ["{n} reprices {p} higher in {h}", "Demand lifts {n} {p} in {h}", "{n} leads {h} gainers, up {p}",
                 "Buyers absorb {n} supply in {h}; price up {p}", "{n} breaks higher in {h}, {p}"],
        "color": ["{n} catches a bid in {h}, up {p}", "{h} traders chase {n} {p} higher", "{n} runs {p} in {h}",
                  "Hot hand: {n} pops {p} in {h}", "{n} rips {p} in {h}"],
        "flavor": ["{n} prices climb {p} in {h} halls", "Adventurers pay {p} more for {n} in {h}",
                   "{h} goblins mark {n} up {p}", "{n} in demand across {h}, up {p}", "Coin flows to {n}: {p} in {h}"],
    },
    "rise_big": {
        "wire": ["{n} soars {p} in {h}", "{n} surges {p} in {h}", "{n} jumps {p} in {h}", "{h}: {n} up {p}"],
        "desk": ["{n} reprices sharply in {h}, up {p}", "{p} gain for {n} in {h} as sellers step back",
                 "Outsized move: {n} {p} higher in {h}", "{n} gaps up {p} in {h}"],
        "color": ["{n} rockets {p} in {h}", "{n} goes vertical in {h}, up {p}", "Moonshot: {n} {p} in {h}",
                  "{n} squeezes {p} higher in {h}"],
        "flavor": ["{n} worth its weight in gold in {h}: up {p}", "Gold rush for {n} in {h}, up {p}",
                   "Everyone in {h} wants {n}: price up {p}", "{h} auctioneers can't keep {n} on the shelf, up {p}"],
    },
    "fall": {
        "wire": ["{n} down {p} in {h}", "{n} slips {p} in {h}", "{n} falls {p} in {h}", "{h}: {n} declines {p}",
                 "{n} lower by {p} in {h}"],
        "desk": ["{n} reprices {p} lower in {h}", "Supply weighs on {n} in {h}, down {p}", "{n} leads {h} decliners, off {p}",
                 "{n} gives back {p} in {h}", "Sellers press {n} {p} lower in {h}"],
        "color": ["{n} sold off {p} in {h}", "{h} dumps {n}, down {p}", "{n} slides {p} in {h}",
                  "Sellers knock {n} down {p} in {h}", "{n} bleeds {p} in {h}"],
        "flavor": ["{n} goes cheap in {h}, down {p}", "Bargain bins fill with {n} in {h}, down {p}",
                   "{h} merchants slash {n} {p}", "{n} out of favour in {h}: down {p}", "{n} loses its shine in {h}, {p} lower"],
    },
    "fall_big": {
        "wire": ["{n} plunges {p} in {h}", "{n} tumbles {p} in {h}", "{n} drops {p} in {h}", "{h}: {n} down {p}"],
        "desk": ["{n} reprices sharply lower in {h}, down {p}", "Heavy selling takes {n} {p} lower in {h}",
                 "Outsized drop: {n} off {p} in {h}", "{n} gaps down {p} in {h}"],
        "color": ["{n} craters {p} in {h}", "Bottom falls out of {n} in {h}, down {p}", "{n} in free fall in {h}, {p} lower",
                  "Fire sale: {n} {p} lower in {h}"],
        "flavor": ["{n} crashes {p} in {h}", "{h} goblins dump {n} at {p} off", "{n} floods the {h} market, down {p}",
                   "Hard times for {n} sellers in {h}: down {p}"],
    },
    "supply_up": {
        "wire": ["{n} listings {t} in {h}", "{n} supply {t} in {h}", "{h}: {n} listings {t}", "More {n} listed in {h}: supply {t}"],
        "desk": ["{n} supply {t} in {h}; watch the price", "Inventory build: {n} listings {t} in {h}",
                 "{h} sellers add {n}: listings {t}", "{n} stock {t} in {h}, pressure on price"],
        "color": ["Supply wave: {n} listings {t} in {h}", "{h} sellers pile into {n} as listings {t}",
                  "{n} floods {h}: listings {t}", "Everyone's posting {n} in {h}: listings {t}"],
        "flavor": ["Farmers flood {h} with {n}: listings {t}", "{n} pours into the {h} auction house, listings {t}",
                   "Bags emptied: {n} listings {t} in {h}", "{h} stalls stacked with {n}, listings {t}"],
    },
    "supply_down": {
        "wire": ["{n} listings {t} in {h}", "{n} supply {t} in {h}", "{h}: fewer {n} listed, supply {t}", "{n} stock {t} in {h}"],
        "desk": ["{n} supply tightens in {h}: listings {t}", "Inventory drawdown: {n} listings {t} in {h}",
                 "{n} listings {t} in {h} as sellers pull back", "Thin book: {n} listings {t} in {h}"],
        "color": ["{n} supply dries up in {h}: listings {t}", "{h} sellers pull {n}: listings {t}",
                  "{n} gets scarce in {h}, listings {t}", "Someone's buying all the {n} in {h}: listings {t}"],
        "flavor": ["{n} vanishing from {h} stalls: listings {t}", "Scarce in {h}: {n} listings {t}",
                   "{h} buyers clear out {n}, listings {t}", "Few {n} left in {h}: listings {t}"],
    },
    "dips": {
        "wire": ["{c} new dips open, led by {n}", "{c} items trade under usual price; {n} deepest", "{n} leads {c} new dips",
                 "Dips: {c} new, {n} the deepest"],
        "desk": ["{c} fresh dips worth a look, led by {n}", "{c} items below their 7-day norm; {n} furthest",
                 "Value screen: {c} new dips, {n} on top", "{c} mispricings open, {n} the widest"],
        "color": ["Bargain hunt: {c} fresh dips, {n} deepest", "{c} items on sale, {n} cheapest vs usual",
                  "Buy the dip: {c} new, led by {n}", "{c} new dips hit the board, {n} first"],
        "flavor": ["{c} bargains for sharp-eyed goblins, {n} best", "Clearance in the halls: {c} dips, {n} deepest",
                   "{c} items slip below their usual price, {n} first among them", "{n} heads {c} new bargains"],
    },
    "sector": {
        "wire": ["{s} sector up {p}", "{s} leads sectors, {p}", "Sectors: {s} {p}", "{s} gains {p}"],
        "desk": ["{s} outperforms, {p}", "Rotation into {s}: {p}", "{s} tops the sector board at {p}", "{s} leads, {p}"],
        "color": ["{s} is the place to be, {p}", "{s} runs {p}", "Money moves into {s}, {p}", "{s} heats up: {p}"],
        "flavor": ["Crafters bid up {s}: {p}", "{s} in demand across the realm, {p}", "{s} shines, {p}", "The realm wants {s}: {p}"],
    },
    "quiet": {
        "wire": ["Quiet trade across houses", "Little change on the auction houses", "Markets steady, no big movers",
                 "Calm session across houses"],
        "desk": ["No standout moves this window", "A range-bound session", "Nothing breaks out this window",
                 "Flat tape, few signals"],
        "color": ["Slow day on the floor", "Crickets on the auction house", "Not much doing this window", "Sleepy session"],
        "flavor": ["Quiet in the auction halls", "The goblins doze: little moves", "A calm day in the trade district",
                   "Few deals struck worth noting"],
    },
    # ---------------- dek (mood line under the headline) ----------------
    "mood_up": {
        "wire": ["Markets firm", "Broad market climbs", "Prices edge higher", "Index higher"],
        "desk": ["A firmer session overall", "Breadth positive", "Risk-on across houses", "Gains outweigh losses"],
        "color": ["Green across the board", "Bulls in charge", "Buyers out in force", "A good day to be long"],
        "flavor": ["Coin flows freely", "Merchants smile today", "A rich day in the halls", "The goblins are pleased"],
    },
    "mood_down": {
        "wire": ["Markets soft", "Broad market eases", "Prices drift lower", "Index lower"],
        "desk": ["A weaker session overall", "Breadth negative", "Risk-off across houses", "Losses outweigh gains"],
        "color": ["Red on the board", "Bears in charge", "Sellers lean on prices", "A rough day to be long"],
        "flavor": ["Purses tighten", "Merchants frown today", "A lean day in the halls", "The goblins grumble"],
    },
    "mood_flat": {
        "wire": ["Markets steady", "Broad market flat", "Little net change", "Index unchanged"],
        "desk": ["A balanced session", "Breadth mixed", "No clear direction", "Gains and losses offset"],
        "color": ["Chop, no trend", "Nobody blinks", "Sideways all session", "A wash overall"],
        "flavor": ["The scales hold even", "Business as usual in the halls", "Steady trade, steady prices",
                   "Neither feast nor famine"],
    },
    # ---------------- summary sentences ----------------
    "overall": {
        "wire": ["Market value of liquid items, weighted by gold traded: {m}. Lowest buyouts: {l}.",
                 "Gold-weighted market value: {m}. Lowest buyout: {l}.",
                 "Liquid items by market value: {m}; by lowest buyout: {l}.",
                 "Index moves, market value: {m}. Lowest buyout: {l}."],
        "desk": ["Weighted by gold traded, liquid items moved {m} on market value, and {l} on lowest buyout.",
                 "The gold-weighted index of liquid items: {m}. Lowest buyouts, the twitchier gauge: {l}.",
                 "On a gold-traded basis, market value went {m}; floor prices went {l}.",
                 "Index read: market value {m}; lowest buyouts {l}, which lead market value by hours."],
        "color": ["Big picture: market value {m}. The cheapest listings: {l}.",
                  "Across the board, market value {m}; lowest buyouts {l}.",
                  "Scoreboard, market value: {m}. Floor prices: {l}.",
                  "Where the gold went: market value {m}, lowest buyouts {l}."],
        "flavor": ["Across the realm's auction houses, market value {m}; the cheapest wares {l}.",
                   "Tally of the halls, market value: {m}. Lowest asking prices: {l}.",
                   "The goblin ledgers show market value {m}, lowest buyouts {l}.",
                   "By the auctioneers' count, market value {m}; floor prices {l}."],
    },
    "house": {
        "wire": ["{h}: {bits}.", "{h} figures: {bits}.", "For {h}, {bits}.", "{h} summary: {bits}."],
        "desk": ["In {h}, {bits}.", "{h} in numbers: {bits}.", "{h} book: {bits}.", "{h} detail: {bits}."],
        "color": ["Over in {h}, {bits}.", "{h} floor: {bits}.", "{h} check: {bits}.", "On the {h} side, {bits}."],
        "flavor": ["In the {h} halls, {bits}.", "From {h}'s auctioneers: {bits}.", "{h} ledger: {bits}.", "{h} report: {bits}."],
    },
    "riser": {
        "wire": ["Top riser: {t2} in {h}, market value {a} → {b} ({p}).", "Leading gainer: {t2} in {h}, {a} → {b} ({p}).",
                 "{t2} rose most in {h}, {a} → {b} ({p}).", "Best: {t2} in {h}, {a} to {b} ({p})."],
        "desk": ["{t2} led {h}'s gainers, {a} → {b} ({p}).", "Best performer: {t2} in {h}, up {q} to {b} (from {a}).",
                 "{t2} outperformed in {h}: {a} → {b}, {p}.", "Top of the {h} board: {t2}, {a} → {b} ({p})."],
        "color": ["{t2} ran hardest in {h}, {a} → {b} ({p}).", "Winner: {t2} in {h}, {a} to {b} ({p}).",
                  "{t2} had the day in {h}: {a} → {b}, {p}.", "Nobody beat {t2} in {h}: {a} → {b} ({p})."],
        "flavor": ["{t2} fetched the best gains in {h}, {a} → {b} ({p}).", "Fortune favoured {t2} in {h}: {a} → {b} ({p}).",
                   "{t2} sellers in {h} did well, {a} → {b} ({p}).", "{t2} prized most in {h}: {a} to {b} ({p})."],
    },
    "faller": {
        "wire": ["Biggest faller: {t2} in {h}, market value {a} → {b} ({p}).", "Leading decliner: {t2} in {h}, {a} → {b} ({p}).",
                 "{t2} fell most in {h}, {a} → {b} ({p}).", "Worst: {t2} in {h}, {a} to {b} ({p})."],
        "desk": ["{t2} was {h}'s weakest, {a} → {b} ({p}).", "{t2} lost {q} in {h}, down to {b} from {a}.",
                 "{t2} underperformed in {h}: {a} → {b}, {p}.", "Bottom of the {h} board: {t2}, {a} → {b} ({p})."],
        "color": ["{t2} got hit hardest in {h}, {a} → {b} ({p}).", "Loser: {t2} in {h}, {a} to {b} ({p}).",
                  "Rough day for {t2} in {h}: {a} → {b}, {p}.", "{t2} took the beating in {h}: {a} → {b} ({p})."],
        "flavor": ["{t2} fell from favour in {h}, {a} → {b} ({p}).", "Hard luck for {t2} sellers in {h}: {a} → {b} ({p}).",
                   "{t2} went cheap in {h}, {a} → {b} ({p}).", "{t2} lost its lustre in {h}: {a} to {b} ({p})."],
    },
    "supply": {
        "wire": ["Biggest supply shift: {t2} in {h}, {a} → {b} units listed ({g} at market value).",
                 "Supply: {t2} in {h}, from {a} to {b} units listed, {g} at market value.",
                 "{t2} listings in {h}: {a} → {b} ({g} at market value).",
                 "Largest listing change: {t2} in {h}, {a} → {b} units ({g})."],
        "desk": ["{t2} listings in {h} went {a} → {b} ({g} at market value), the largest shift in supply.",
                 "Inventory: {t2} in {h} moved {a} → {b} units, {g} at market value.",
                 "Supply side: {t2} in {h}, {a} → {b} listed ({g}); price tends to follow.",
                 "{t2} in {h}: {a} → {b} units listed, a {g} change in listed value."],
        "color": ["Watch {t2} in {h}: listings {a} → {b} ({g} at market value).",
                  "{t2} in {h} went from {a} to {b} listed ({g}).",
                  "The {t2} pile in {h}: {a} → {b} units ({g}).",
                  "Big shuffle in {t2} on {h}: {a} → {b} listed, {g}."],
        "flavor": ["{t2} stocks in {h}: {a} → {b} units on offer ({g}).",
                   "{h} auctioneers counted {a}, now {b} {t2} ({g} at market value).",
                   "{t2} on the {h} shelves: {a} → {b} ({g}).",
                   "Merchants in {h} now hold {b} {t2}, from {a} ({g})."],
    },
    "dipline": {
        "wire": ["{c} since the window opened, deepest {t2} in {h} at {a}, {o} under its usual {u}; {r}.",
                 "Dips: {c}. Deepest: {t2} in {h}, {a} vs usual {u} ({o} off); {r}.",
                 "{c}; {t2} in {h} the deepest at {a} ({o} under {u}); {r}.",
                 "New dips: {c}, led by {t2} in {h} at {a} against {u}; {r}."],
        "desk": ["Dips: {c} since the window opened. {t2} in {h} is the deepest, {a} against a usual {u} ({o} off); {r}.",
                 "Screen: {c}. {t2} in {h} trades {o} under its 7-day low median ({a} vs {u}); {r}.",
                 "{c} on the dip screen; widest is {t2} in {h}, {a} vs {u} ({o}); {r}.",
                 "Mean-reversion setups: {c}. {t2} in {h} furthest off, {a} vs {u}; {r}."],
        "color": ["Fresh bargains: {c}, led by {t2} in {h} at {a} ({o} under its usual {u}); {r}.",
                  "Sale rack: {c}. {t2} in {h} at {a}, normally {u}; {r}.",
                  "{c} to shop. Pick of the bunch: {t2} in {h}, {a} vs {u} ({o} off); {r}.",
                  "Cheap stuff: {c}, best is {t2} in {h} at {a} ({o} off {u}); {r}."],
        "flavor": ["{c} for the thrifty: {t2} in {h} at {a}, usually {u}; {r}.",
                   "The auctioneers let {c} slip; {t2} in {h} goes for {a} ({o} under {u}); {r}.",
                   "{c} in the bargain bins, {t2} in {h} best at {a} vs {u}; {r}.",
                   "Thrifty adventurers take note: {c}, {t2} in {h} at {a} ({o} off); {r}."],
    },
    "hotfix": {
        "wire": ["Hotfix watch: \"{x}\" ({i}).", "Patch note: \"{x}\" ({i}).", "Blizzard: \"{x}\" ({i}).", "Hotfix: \"{x}\" ({i})."],
        "desk": ["From the patch notes: \"{x}\" ({i}).", "Policy watch: \"{x}\" ({i}).",
                 "Catalyst: \"{x}\" Price since: {i}.", "Fundamentals: \"{x}\" ({i})."],
        "color": ["Blizzard change in focus: \"{x}\" ({i}).", "Heads up from Blizzard: \"{x}\" ({i}).",
                  "The devs say: \"{x}\" ({i}).", "Rule change: \"{x}\" ({i})."],
        "flavor": ["Word from on high: \"{x}\" ({i}).", "Heralds proclaim: \"{x}\" ({i}).",
                   "News from the Titans' workshop: \"{x}\" ({i}).", "By royal decree: \"{x}\" ({i})."],
    },
}

# ---------------- patch-note articles (News › Patch notes) ----------------
# {n} item, {x} the note's text, {p} percent, {h} house, {why} the rule's reason (lower case),
# {conf} low / medium / high, {d} the note's date
T.update({
    "patch_up": {
        "wire": ["Blizzard buffs {n}", "Hotfix lifts {n}", "{n} improved in latest hotfix", "Patch note: {n} gets better"],
        "desk": ["Demand catalyst for {n} in latest hotfix", "{n}: hotfix reads bullish", "Upgrade for {n} may lift demand",
                 "Hotfix improves {n}; watch for a re-rate"],
        "color": ["{n} gets a glow-up from Blizzard", "Good news, {n} holders", "Blizzard throws {n} a bone",
                  "{n} just got better. Price next?"],
        "flavor": ["The Titans smile on {n}", "{n} blessed by the latest decree", "Heralds sing of a stronger {n}",
                   "Adventurers rejoice: {n} improved"],
    },
    "patch_down": {
        "wire": ["Blizzard nerfs {n}", "Hotfix trims {n}", "{n} weakened in latest hotfix", "Patch note: {n} changed for the worse"],
        "desk": ["Demand headwind for {n} in latest hotfix", "{n}: hotfix reads bearish", "Downgrade for {n} may cut demand",
                 "Hotfix weakens {n}; watch for a re-rate lower"],
        "color": ["{n} takes a hit from Blizzard", "Bad news, {n} holders", "Blizzard swings the nerf bat at {n}",
                  "{n} just got worse. Price next?"],
        "flavor": ["Ill winds for {n}", "{n} diminished by the latest decree", "Heralds bring grim news for {n}",
                   "Merchants sigh: {n} weakened"],
    },
    "patch_none": {
        "wire": ["Hotfix touches {n}", "{n} named in latest hotfix", "Patch note mentions {n}", "Blizzard changes {n}"],
        "desk": ["{n} in the patch notes; no clear price read", "Hotfix note on {n}: neutral for now",
                 "{n} change flagged, direction unclear", "Watch list: {n} named by Blizzard"],
        "color": ["{n} pops up in the patch notes", "Blizzard pokes at {n}", "{n} gets a mention from the devs",
                  "Heads up on {n}"],
        "flavor": ["Word from on high concerns {n}", "{n} named in the latest decree", "Heralds speak of {n}",
                   "A change comes to {n}"],
    },
    "patch_call": {
        "wire": ["Rule-based read: {why}, so {dir} ({conf} confidence).", "Our call: {dir}. Reason: {why} ({conf} confidence)."],
        "desk": ["The model's read is {dir}: {why}. Confidence is {conf}.", "Expected direction {dir}, on the rule \"{why}\" ({conf} confidence)."],
        "color": ["Gut call from the rules: {dir}, because {why} ({conf} confidence).", "Our bet: {dir}. Why: {why} ({conf} confidence)."],
        "flavor": ["The goblin seers foretell {dir}: {why} ({conf} confidence).", "Reading the runes: {dir}, for {why} ({conf} confidence)."],
    },
    "patch_since": {
        "wire": ["Since the note, market value in {h} is {p}.", "{h} market value since the note: {p}."],
        "desk": ["Price since the note: {p} in {h}.", "{h} has moved {p} on market value since the change."],
        "color": ["Scoreboard since the note: {p} in {h}.", "In {h}, it's {p} since Blizzard spoke."],
        "flavor": ["Since the decree, {h} prices are {p}.", "The {h} halls have moved {p} since the news."],
    },
    "patch_scored": {
        "wire": ["Three-day check against the market: {p}, the call was {s}.", "Scored on 3 days before and after, net of the market: {p}, {s}."],
        "desk": ["Over the 3 days after versus the 3 before, market value moved {p} against the market as a whole: the call scored {s}.",
                 "Backtest of the call: {p} across the 3-day window, net of the market's move, {s}."],
        "color": ["Verdict after 3 days, against the market: {p}, so the call was {s}.", "Three days later, net of the market: {p}. Call: {s}."],
        "flavor": ["Three dawns on, prices moved {p}; the seers were {s}.", "After three days the ledger shows {p}: {s}."],
    },
})

# Blackwater routes: buy in {a}, sell in {b} for {p} after the cut; {n} the item
T.update({
    "gap": {
        "wire": ["{n}: buy in {a}, sell in {b} for {p} after the cut", "{p} route for {n} from {a} to {b}",
                 "{n} {p} dearer in {b} than {a}, after the cut", "Gap: {n}, {a} to {b}, {p}"],
        "desk": ["Arbitrage: {n} from {a} into {b} clears {p} after the cut", "{a}–{b} spread on {n} opens to {p}",
                 "{n} mispriced across houses: {p} from {a} to {b}", "Cross-house trade: {n}, {a} to {b}, {p} net"],
        "color": ["Easy money? {n} {a} to {b} nets {p}", "{n} cheap in {a}, rich in {b}: {p} after the cut",
                  "Run {n} from {a} to {b} for {p}", "{p} on the table: {n}, {a} to {b}"],
        "flavor": ["Smugglers' route: {n} from {a} to {b}, {p} after the goblins' cut",
                   "Caravans wanted: {n}, {a} to {b}, {p} profit", "The Blackwater crossing pays {p} on {n} from {a}",
                   "{n} fetches {p} more in {b} than {a}, cut paid"],
    },
})
