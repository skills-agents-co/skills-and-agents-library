# League history: what exists, the backfill, the weekly capture

No database. Each league keeps a few small CSV files that the brief reads and appends to. The point of history is narrow: price FAAB bids against what this league actually pays, measure the user's real tendencies (waiver yield, lineup edge, trade record), and keep the decision log honest.

## What each platform gives through Flaim

Verified against real leagues in September 2026. Yahoo was verified on one 10-team redraft league with waiver priority; cells marked *untested* are still hypotheses.

| Data | ESPN | Sleeper | Yahoo (partly verified) |
|---|---|---|---|
| Past standings, records, points | Yes, back many seasons | Yes | Yes |
| Verified playoff finish / champion | Yes (`finalRank`, `championshipWon`) | Yes | **No** (outcome fields null even on a completed season; ask the user) |
| Past drafts | Yes (player IDs; resolve names from box scores) | Yes, plus current pick ownership | Expected, no pick ownership (*untested*) |
| Past-season transactions | **No.** Flaim returns `ESPN_SEASON_NOT_SUPPORTED` | **Yes**, per week (Flaim or public API) | **No.** Only a rolling 14-day window, even this season |
| Weekly box scores, starters + bench + points | **Yes**, 2018 on (`get_matchups` with `detail: "players"`, one matchup per call) | Starters only, no per-player points | **Yes**, through `get_roster` with `week`: each player's `points` and `selectedPosition`, one call per team-week. No NFL team or injury status on past weeks |
| Team weekly projections | Current week only (`totalProjectedPoints`) | Browser only | `projectedPoints` per team in `get_matchups` |
| FAAB bids | Current season only | Yes | Current window only (*untested*: the tested league used priority) |
| Market ownership rates | ESPN-wide rostered and started, current only | Not provided | Yahoo-wide rostered only, no started rate, current only |

The two big platforms are gapped in opposite places. **ESPN** has rich past box scores but no past transactions. **Sleeper** has every past transaction but thin box scores. **Yahoo** has the box scores but keeps the least transaction history, so its weekly capture matters most.

## Backfill (at setup, once)

Run in this order. Stop and report if calls start failing. Don't loop on errors.

1. `get_ancient_history` for the list of seasons in this league.
1b. **Current-season transactions, week 0 to now** (`get_transactions` per week, `count: 100`), completed ones only, filtered as in the weekly capture below. On ESPN these disappear after the season, so capture them first. On Yahoo only the last 14 days come back whatever `week` you pass, and every row has `week: null`: capture the window once, assign each row's week from its `date`, and record in the profile that earlier weeks were already gone.
2. **Standings** for every season: `get_standings` per season → `seasons.csv`.
3. **Drafts** for the last three seasons, the user's picks only (`get_draft` with the user's `team_id`, far cheaper than the full board) → `drafts.csv`. ESPN returns player IDs only; resolve names from any box score or roster, since ESPN player IDs are stable across seasons. Leave unresolved names blank.
4. **The user's own box scores** for last season by default (a second season on request), where the platform supports it (ESPN: `get_matchups`, `detail: "players"`, the user's `team_id`, weeks 1 to the end of the regular season; Yahoo: `get_roster` with `week` and the user's `team_id` *for that season*, which may differ from this season's) → `my_weeks.csv`. This is about 14–17 calls per season. Keep only the user's rows. ESPN box scores have **no position field**: take positions from the current roster, from `get_players`, or from where the player was slotted when started.
5. **Sleeper only:** every season's transactions, matchups and standings. With a browser, use the single in-page pass in `sleeper.md` and save only the summaries (Sleeper keeps the raw history, so it can be re-pulled any time). Without a browser, use Flaim `get_transactions` per week with `count: 100`, and say a week may be truncated if it returns exactly 100 rows.
6. **ESPN only, reconstructed moves:** diff consecutive weeks of the user's box-score rosters. A player appearing is an add or trade-in, a player disappearing is a drop or trade-out. Write these with `source=reconstructed` and no bid. Say clearly in any analysis that they're reconstructed and carry no FAAB.

League-wide box scores (every matchup, every week) are opt-in. On ESPN they cost one call per matchup: about 100 per season in a 12-team league.

## Weekly capture (every brief)

Append the week just finished, before analysing it:

- The week's **completed** transactions, with winning bids → `transactions.csv` (`source=provider`). Never store another team's trade proposals or declined, withdrawn or canceled offers. Store the user's own failed bids; store other teams' failed bids only if the profile records that the app shows them to every member, and otherwise write `n/a`.
- The user's box score → `my_weeks.csv`.
- Results for every matchup → `matchups.csv`.
- ESPN/Yahoo: this week's market rates for the user's roster and the top waiver candidates → `ownership.csv`. Rates are only useful as week-over-week moves, and there's no history of them unless it's captured. On Yahoo write `pct_started` as `n/a`.

**If a week was missed on ESPN, its bids are gone for good.** On Yahoo, one missed week can still be recovered from the 14-day window at the next run; two missed weeks lose data for good. Either way, say so in the brief rather than filling the gap with guesses, and suggest the scheduled task. On Yahoo, de-duplicate against rows already in `transactions.csv`, since consecutive windows overlap.

## Files

    seasons.csv       season, team_id, team_name, owner, wins, losses, ties, points_for, points_against, seed, final_rank, champion, outcome_confidence
    drafts.csv        season, round, pick, overall, team_id, owner, player_id, player_name, price_or_round, is_keeper
    transactions.csv  season, week, date, type, team_id, owner, added, dropped, faab_bid, failed_bid, trade_detail, source
    my_weeks.csv      season, week, player_id, player_name, position, lineup_slot, started, points
    matchups.csv      season, week, team_id, owner, points, opponent_id, opponent_points, result
    ownership.csv     date, week, player_id, player_name, position, pct_rostered, pct_started, available

Key everything on **team_id**, with the team name from that season (and the owner name if the user supplied one). Team names change every season; ESPN team IDs have stayed with the same franchise. **Yahoo is the exception:** the same franchise has changed `team_id` between seasons, so a `team_id` only means something alongside its season. On Yahoo, fill `owner` on every row from that season's `ownerName`, keep a per-season `team_id` → owner map in the profile, and compare franchises across seasons by owner, never by `team_id`.

Never write 0 for a missing bid or score, and **never leave a cell blank; a blank can't say why it's empty.** Write `NA` for not captured, `n/a` for not applicable (e.g. `faab_bid` in a waiver-priority league, `owner` when the user chose team names) and `none` for a real absence (a claim with no drop). **Date every captured row from the transaction's own timestamp, never from the run's clock,** and treat a date equal to today's as suspect. A week-1 claim can't carry a week-2 date, and a row's date should fit its neighbours in a sorted file. A wrong date in a file the platform can't reissue is permanent. When merging a file, compare its size with the original's; a mismatch of even a few bytes is a lead to follow, not noise to round off. In Google Drive, verify a write with `read_file_content`, not a search snippet: search previews collapse empty cells and look misaligned even when the sheet is fine.

## What to compute from it

- **FAAB market:** median season spend per team, price per claim by team, how many teams exhaust the budget, what a top-decile bid looks like. Recompute each preseason.
- **Waiver yield:** the user's adds, points per add, and spend per add, against the league. This is usually where a real leak shows up.
- **Lineup edge:** the start/sit test in SKILL.md, run on `my_weeks.csv`.
- **Trade record:** points gained and lost after each trade (Sleeper: full history; ESPN/Yahoo: from the season capture began). Report both raw points and points scored in a starting slot. A player who scores on the other team's bench didn't help them, so raw totals alone can make a trade look worse than it was.
- **Tiebreak stakes:** if seeds break on points-for, how often the margin was small.
- **Schedule luck:** the user's rank in points for and points against each season. A team that scores well and finishes .500 because it faced the most points in the league needs different advice from a team that's simply mediocre.

Report every figure with its sample size and the seasons it covers.
