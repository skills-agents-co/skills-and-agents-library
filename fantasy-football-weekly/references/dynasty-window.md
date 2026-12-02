# Dynasty window check: push, hold, retool or rebuild

**Dynasty leagues only** (and keeper leagues, in a lighter form: see the end). Skip this for redraft leagues.

Every weekly brief in a dynasty league ends with a short window check. It says which of four stances fits the team right now, why, and the one or two moves that fit it. The stance comes from three separate questions, answered with data rather than feel:

1. **Can this team win the title this season?** A season simulation gives playoff odds and title odds.
2. **What is this roster worth, and how long will that last?** Market trade values, the age of the core, and pick capital.
3. **What can the team pay with, and who will take it?** A currency audit of the user's tradeable assets, matched to what each other team is actually doing and how the league sets draft order.

A team can be strong on one and weak on the other: good now but old (sell before the cliff), or bad now but young and rich in picks (be patient). That split is the whole point.

## 1. Season odds: simulate the rest of the season

Run it in the browser (in-page JavaScript), not in the chat. 10,000 simulations take about a second.

- **Team strength.** For each team, take its best possible lineup under this week's projections (Sleeper's projections endpoint, or ESPN's through the browser; see the platform files). On Yahoo, Flaim's `get_matchups` gives a team-level `projectedPoints` per side; it projects the lineup as set rather than the best possible one, so say it's a proxy. Blend that with the team's actual scores so far, weighting the projection as worth two games: `strength = (2 × projected + sum of actual scores) / (2 + games played)`. Use `pts_ppr`, `pts_half_ppr` or `pts_std` to match the league's scoring.
- **Uncertainty.** Every simulation draws each team's true strength once, with a spread that shrinks as the season goes on: SD = 14 / √(1 + weeks played / 4). Then each game adds a weekly spread of about 24 points. **Without the team-level spread the odds come out overconfident.** In testing, the first version showed 100% playoff odds after two weeks.
- **The league's real format** from the profile: remaining schedule (Sleeper `/matchups/<week>` lists future pairings; ESPN via Flaim `get_matchups` for future weeks; Yahoo future weeks are untested, so check them and fall back to asking the user), median games if the league has them (top half of scores each week gets a win), number of playoff teams, byes, and the seeding tiebreaker.
- **Output per team:** playoff %, title %, and rank. Report the user's line and the league's top three.

Before about Week 4, say the odds lean mostly on projections.

## 2. Roster value, age and pick capital

- **Market values:** FantasyCalc's public dynasty values, fetched in the browser with the league's format:
  `https://api.fantasycalc.com/values/current?isDynasty=true&numQbs=<1, or 2 for superflex/2QB>&numTeams=<teams>&ppr=<0, 0.5 or 1>`
  Each entry has `player.sleeperId` (match Sleeper rosters directly; match ESPN and Yahoo players by name and position), `player.maybeAge`, `player.position` and `value`. It also values draft picks by year and round ("2027 1st", "2027 2nd"...). Verified Sept 2026. It's an unofficial public API. **If it fails, don't guess a team-value rank.** Rank teams instead by rest-of-season strength from section 1 plus a roster count of startable players by position, report core age from birth dates (Sleeper `/v1/players/nfl`; ESPN: ask or skip) and the near-cliff share by age alone, and say plainly that market values were unavailable, that pick capital is therefore unpriced, and that the stance rests on odds and age only. With no pick values, a push or rebuild call that hinges on pick capital drops to "hold" until the values come back.
- **Team value** = player values + the value of every future pick the team owns (use the pick ledger: own picks not traded away, plus picks acquired). Rank all teams.
- **Core age:** the value-weighted average age of the team's 11 most valuable players.
- **Value near the cliff:** the share of player value in players within a year of the usual age drop-off: RB 26+, WR and TE 29+, QB 33+. These are rough rules of thumb, so report the share and name the players rather than treating the cutoff as exact.

## 3. Can the user actually pay? The currency audit

A stance is only useful if the user can act on it. Before recommending a push, list what the user could trade, grouped by who would want it:

- **Picks:** every future pick the user owns, by year and round with its value, and which future years aren't open for trading yet (Sleeper opens them a few seasons out). Teams with no picks left in the tradeable years say so up front.
- **Tank-safe assets:** players who add little to a team's points this season: injured-reserve and PUP players, taxi-squad players, rookies and deep bench stashes who wouldn't start. These are the only players a tanking team will take (see section 4).
- **Producing depth:** backups who score. Only contenders and teams on the fence want these.
- **FAAB,** if the league allows trading it (Sleeper trades carry a `waiver_budget` field; check past trades, or ask once).

Total each group's value and compare it to a realistic price for the targets, at least market value plus a premium when the other side isn't looking to sell. If the user can't cover even one meaningful upgrade, **say so and downgrade the push**: "push within your means" (position-for-position swaps with other contenders, or trading two depth pieces for one better player) or hold. Never recommend paying with assets the user doesn't have.

## 4. What the other teams are really doing

Label every other team twice, and trust the second label when they disagree. Re-read each team's last seven days of trades before every label; in testing, a team was called a seller the day after it traded a first-rounder to buy veterans.

1. **By the numbers:** the same odds and value used for the user.
2. **By behaviour:** net pick value, net player value and net projected points moved in or out through trades since the last rookie draft, plus the average age of players in and out. A team piling up picks and shedding points is tanking or rebuilding, whatever its record says. A team sending picks out for veterans is buying, even at 0-4.

**Know how the league sets draft order, because it decides what a tanking team will accept.** Rookie draft order for non-playoff teams usually follows one of: worst record, fewest points for, **lowest max PF** (the team's best possible lineup each week, the anti-tanking rule), or a lottery. It's rarely a platform setting, so work it out from history and confirm it once. Compare the last two rookie drafts' slot order (Sleeper `/v1/draft/<id>` → `slot_to_roster_id`) against the previous season's wins, points for (`fpts`) and max PF (`ppts` on Sleeper rosters). If one ordering matches both years exactly, show the evidence and ask the user to confirm, then store the rule in the profile.

What the rule means for trades:

- **Max-PF order:** tanking teams won't take anyone who scores, **even on their bench**, because max PF counts the best possible lineup. Offer only tank-safe assets and picks.
- **Record or points-for order:** tanking teams will stash producing players on the bench. They mostly avoid starting them.
- **Lottery:** the incentive to tank is weaker, so more teams will deal normally.

**Where sellers really are.** Tanking teams usually keep their young producers and have already sold their old ones. The better sources for a contender are often teams stuck in the middle or retooling that still hold productive veterans near the age drop-off, and the price is usually young or injured players who don't score this season.

## 5. The four stances

| Stance | Typical signs | What it means |
|---|---|---|
| **Push** (all-in) | Title odds at least twice the league average (100% ÷ teams), or playoff odds 75%+ with team value in the top third, **and the currency audit covers at least one meaningful upgrade** | Buy starters for this season, paying with what the audit shows the sellers will take. Without the currency, it's "push within your means": swaps and consolidation trades with other contenders. |
| **Hold** | Playoff odds roughly 40–75%, value mid-pack | Make only moves that help now *and* later. Don't sell core players, don't overpay for rentals. |
| **Retool** (partial rebuild) | Playoff odds under ~40%, but team value in the top half; or a high share of value near the cliff | Sell players near the cliff while their value holds, keep the young core, add picks and young players. Aim to contend again next season. |
| **Rebuild** (full) | Playoff odds under ~20% and team value in the bottom half, or an old core (value-weighted age 28+ with 30%+ of value near the cliff) | Turn every non-core veteran into picks and young players. Take losses now. Plan around the rookie draft. |

These are starting points, not formulas. When signals conflict (say, strong odds but an old core), say so and explain which one should win and why.

**Guardrails**

- **Don't flip-flop.** Change the stance only after the new verdict has held two weeks running, unless the trade deadline is within two weeks. When it changes, name the trigger that fired (a core injury, falling out of the top half in points for, the deadline passing). A stance should never change because of a trade idea: set the stance first, then pick the trades that fit it.
- **Ask what the stance actually gains.** Retooling or punting the season pays off through a better draft pick. If the user's own next first-rounder belongs to another team, or the league's draft order doesn't reward losing (see section 4), missing the playoffs gains nothing. Say so.
- **The urgency check.** Before any push trade made on a hot start or an injury scare, ask whether the user would make it at the same price in two weeks. Both of the costliest trades in testing happened in exactly those moments, on the same afternoon.
- **Selling an injured core player:** read the reported timeline (games or the season) and price the injury discount in the user's favour. Never sell at the discount *and* add a premium. When buying an injured player from a team that's out of it, the user is the one taking the discount.
- **The user's stated plan wins, and the data gets its say.** If the profile says "title push" and the numbers say retool, report the disagreement plainly with the numbers, then work within the user's plan unless they change it.
- **Deadline countdown.** From four weeks before the trade deadline, say how many trade windows are left. After the deadline, the stance carries into the offseason: the rookie draft, the summer trade market, and which players to sell before they age.
- **Values are market consensus, not truth.** Use them to spot mismatches (a player the market prices well above his role, or below it), not to grade trades mechanically. The existing trade rules still apply: stress-test both sides, and don't fix a direct rival's hole unless the user clearly wins.

## 6. Turning the stance into moves

Label every other team with its own stance from the same data; this gives the trade map.

- **Push:** buy productive veterans from teams that are out of it but not tanking hard (stuck in the middle or retooling), paying with tank-safe assets. From tanking teams, expect them to accept only picks and tank-safe players. If the user has no picks, name exactly which assets from the audit would pay, and check the total against the price.
- **Retool / rebuild:** sell near-cliff players to teams in push, especially the ones missing that position. Ask for picks from teams likely to finish low (their picks will land early) and for young players.
- **Hold:** look for trades that swap one old starter for a younger one of similar value.

At most two concrete moves a week. "No move" is a valid answer.

## 7. Output: "Window check" section of the brief

Three or four sentences:

1. The stance, the user's playoff and title odds with their rank, and team value rank.
2. The one or two facts driving it (for example: youngest core among contenders, no pick capital, 38% of value near the cliff), and **what the user can actually pay with**.
3. The fitting move or moves, with which teams are the natural partners and why.
4. What would change the call (for example: "two more losses, or an injury to either QB, moves this to hold").

## Keeper leagues

Use the same odds simulation. Replace dynasty value with next season's keeper value: players the user could keep, what each costs (from the profile's keeper rules), and whether the team is better off trading for players it can keep. The stances collapse to two: push this season, or position for next season's keepers and draft. Check what the keeper rule lets a trade carry. Where only a team's own draft picks can be kept, a player acquired by trade has no keeper value to his new team, so an eliminated team gains nothing for next year from any trade. Pitch trades to them as fair on this season's points.
