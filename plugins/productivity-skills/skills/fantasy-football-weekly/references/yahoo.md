# Yahoo

Flaim calls: platform `yahoo`, sport `football`.

**Status: partially verified.** Setup, a one-season backfill and a weekly brief were run end to end
against a live **10-team redraft league with waiver priority** in September 2026. Everything marked
*verified* below came from that run. Keeper leagues, auction drafts, FAAB leagues, divisions and
`get_draft` on Yahoo are still untested — treat those as hypotheses and report what you see.

## What Flaim gives

- **League info — more than previously documented (verified).** `get_league_info` returns `numTeams`,
  `scoringType` (`head`), `currentWeek`, `startWeek`, `endWeek`, `isFinished`, `draftStatus`,
  `draftType`, `isAuctionDraft`, `isProLeague`, **`usesFaab`**, `tradeEndDate`, `tradeRatifyType`,
  `tradeRejectTime`, and a `teams[]` array carrying `teamId`, `teamName` and **`ownerName`**.
- **Owner names are available on Yahoo (verified).** Unlike ESPN, Flaim returns a real `ownerName`
  per team. Offer to key the brief on owner names without asking the user to type them. No emails.
- **`usesFaab` is the reliable waiver-system flag (verified).** In the tested priority league
  `usesFaab` was false, `faabBalance` was null for every team, and every transaction row carried
  `faab_bid: null` and `waiver_priority: null`. Read the flag, never the balance.
- **Standings.** `rank` is Yahoo's own order. Also live `waiverPriority` (1 = first claim) and
  `faabBalance`. **`madePlayoffs` and `playoffSeed` are unreliable (verified):** in week 3 of a
  10-team league, `madePlayoffs` was true for seeds 1–8, and it was *also* true for seeds 1–8 in a
  completed prior season. Do not infer the playoff team count from it. Ask the user.
- **Outcome fields are null even on a completed season (verified).** `finalRank`,
  `championshipWon`, `playoffOutcome` and `outcomeConfidence` were all null for a season with
  `seasonComplete: true`. Past champions must come from the user.
- **Matchups.** Summary only; `detail: "players"` returns `MATCHUP_DETAIL_UNSUPPORTED` (ESPN football
  2018+ only). Two quirks, both verified: the response labels `scoringType` as `"categories"` with
  `scoringTypeRaw: "head"` — the totals are ordinary fantasy points, so don't read it as a category
  league; and each side carries a weekly **`projectedPoints`**, which is undocumented and useful for
  team-strength work.
- **Rosters — per-player points DO come back (verified).** `get_roster` with `week` returns each
  player's `points` and `selectedPosition` for that week. **This is the answer to the old first-run
  question: yes.** `my_weeks.csv` and the lineup-edge test in `method.md` both work on Yahoo.
  Historical snapshots set `limitations.playerProTeamAvailable: false` (no NFL team) and carry no
  injury status; the *current* roster does include both `team` and `status`.
- **Transactions: a rolling 14-day window only (verified).** `window.mode` comes back as
  `recent_two_weeks_timestamp` with `start_timestamp_ms` / `end_timestamp_ms` and
  `dropped_invalid_timestamp_count`. `week` is null on every row — assign it from `date`.
  `week` as a request parameter is ignored. **Capture every week without fail.** Consecutive weekly
  windows overlap, so de-duplicate against the ledger (date, team, players added and dropped) before
appending. One missed week is still recoverable at the
  next run; two are not.
- **Free agents.** `percentOwned` is a Yahoo-wide market rate. **`percentStarted` is not available**
  (`capabilities.startedRate: false`), so the rostered-vs-started read in SKILL.md cannot be run on
  Yahoo — say so rather than substituting the roster rate, and read the role from snap share and
  targets in current reporting instead. In the tested 10-team league, players at 78–83% Yahoo-wide
  rostered were sitting available, one of them on the exempt list: in a small league a high rate on
  an available player is not evidence of anything. `acquisitionState` is also absent
  (`capabilities.acquisitionState: false`), so free agent and waiver claim can't be told apart: call
  them "available players" and don't promise an immediate add.
- **Keepers.** `isKeeper` may appear, but Yahoo has only been observed returning cost as false. No
  numeric keeper cost. Get keeper costs from the user.
- **Drafts.** Expected to return completed results with no pick-ownership ledger, but `get_draft` was not exercised in the 2026 run. Treat it as untested.

## Two structural gotchas

- **`team_id` is NOT stable across seasons (verified).** The same franchise was `team_id` 8 in one
  season and 9 the next. ESPN's "key everything on `team_id`" rule does not port to Yahoo: ledgers
  need a per-season `team_id` → owner map, and `seasons.csv` rows must be read against the season's
  own mapping.
- **The league ID changes every season (verified),** including its numeric game prefix
  (`<prefix>.l.<id>` → a different prefix *and* a different id the next season). Match leagues the way Sleeper is matched: `get_ancient_history` groups seasons
  under a stable recurring key (`yahoo:football:<id>`) in `oldSeasonsFromActiveLeagues`.

## Player status codes

Seen in the wild: `Q`, `D`, `O`, `IR`, `IR-R`, `NA`, `CEL`.

- **`CEL` is the commissioner's exempt list** — the player cannot practice or play. Treat as
  unrosterable, not as a discount. A high `percentOwned` on a `CEL` player is stale market, not value.
- **`NA`** can mean the player is not on an NFL roster at all. In the tested league a released
  free-agent WR still showed a former NFL team next to an `NA` status. **Always confirm `NA` against
  news before recommending or keeping the player** — Yahoo's team field alone will mislead you.

## League settings

Flaim does **not** return, on Yahoo: the scoring table (only `scoringType: "head"`), the playoff team
count, playoff start week, seeding tiebreaker, waiver process day, waiver order reset, lineup lock,
or divisions. Ask the user for those, grouped into one short question, or read them from Yahoo's own
settings page in the user's logged-in browser. Everything else on the setup checklist now has a
Flaim source — see `setup.md`.

## What that means for the brief

Yahoo keeps the least transaction history of the three platforms but, contrary to the earlier
assumption, it has **enough box-score detail for the full weekly and lineup-edge analysis**. On a
first run, backfill standings and drafts, ask the user for past champions, and make the case for the
weekly scheduled task: without it, the waiver-yield analysis never gets data, and anything older than
14 days is gone for good.

The short window also limits the decision log. In the tested league, the brief couldn't judge
whether a costly Week 1 lineup was a process error, because the moves around it had already
dropped out of Flaim. So on Yahoo, write the context of a notable decision (who was added and
dropped around it, what designations were showing) into the decision log in the week it happens,
not only when it turns out to have cost points.

The tested league had no median game, which matches the setup checklist's "n/a on Yahoo". If a
Yahoo league turns out to play the median, record how it showed up.

## Still open — record answers when you hit them

1. FAAB Yahoo leagues: do transaction rows carry `faab_bid`, and does `faabBalance` populate?
2. Keeper and auction Yahoo leagues: what does `get_draft` return, and any numeric keeper cost?
3. Divisions: does anything expose them?
4. Observed but unexplained: gaps in the `transaction_id` sequence (three IDs absent) while
   `dropped_invalid_timestamp_count` was 0.
