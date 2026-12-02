# Method: the evidence behind the weekly rules

The rules in SKILL.md are the short form. This file holds the findings they came from, and the exact procedures to run. Read it before writing any lineup-edge or hot-hand analysis, before quoting a number from it, and whenever the user pushes back on one of the rules.

Every figure here came from testing against real leagues (two full seasons, ESPN and Sleeper). Report any of them with the sample size and the seasons covered, and say it was measured elsewhere — then re-run it on the user's own league before treating it as true of *their* league.

## Projections and streaks

- **Never use season projections for a weekly call.** They're for roster construction.
- **Don't start a player because he's hot or bench him because he's cold against projection.** In one league's 14,000 player-weeks tested for this skill, beat/miss streaks carried no information about next week: the platform had already repriced the next projection. If the user raises the hot hand, say it was tested and failed, and that availability, role and matchup are the real inputs.
- **Season over season there *is* a signal:** players whose preseason projection jumped a lot after a breakout year tended to miss it badly, and players marked down after a bad year tended to beat it. The market overpays for last year's breakout. Use this at the draft, not weekly.
- About one in eight players projected as clear starters finishes far below projection. RB busts most. Bust exposure is what the FAAB reserve is for.

## Start/sit evaluation

Don't grade start/sit by counting weeks a benched player outscored a starter. That can't separate decision from outcome and punishes depth at volatile positions. Compare the user's lineups against a rule with **strictly less information** (for example: start whoever has the best points per game so far) and report the edge in points per week, next to the league average. **Remove players who scored 0 in a given week (bye, inactive, IR) from the baseline's pool.** Box scores carry no bye or injury flag, and a baseline that happily starts injured players flatters the user badly. In testing, the naive version showed +23 points/week and the corrected one +0.5. If only the user's own box scores were backfilled, there's no league average; say so rather than implying one. That's the fair test, and it often shows start/sit isn't the user's problem.

Run it on `my_weeks.csv` (see `history.md`). On Yahoo, Flaim's `get_roster` with `week` supplies per-player points and slots, so the test runs as on ESPN. Past Yahoo weeks carry no injury status either, so the 0-point removal matters just as much. On Sleeper it needs per-player points from the browser route in `sleeper.md`; without that, say lineup-edge analysis isn't available on this league rather than substituting a weaker test.

Before the test has enough weeks, a brief may report the gap between the user's lineup and the best possible lineup, week by week. Label it a gap, not a start/sit grade, and check each large week against the process-error triggers (designation at lock, game already locked) before calling it a mistake.

One near-miss worth knowing so it isn't rediscovered: one bucket of started WRs on a three-week beat streak looked like a real fade (several standard errors out), but the same WRs on four-week-plus streaks showed nothing. A finding that fails to replicate one step further along the same axis is noise.

## What went wrong in testing

The rules in SKILL.md came mostly from mistakes, the brief's own and the user's, logged in two leagues during the 2026 season (an ESPN 2-QB auction league and a Sleeper superflex dynasty league). They are here so a new user knows why each rule exists and can recognise a repeat. The users caught most of the brief's errors themselves. In one league, 17 of 18 logged process errors were the brief's, and the single error that went uncaught was the one time the user took the advice without checking it. That's why SKILL.md tells the brief not to rely on the user as its error-checker. Quote these as "in testing", never as facts about the user's league.

**Pricing and numbers**

- **A mean priced a contested bid, three times in one week.** Season spend divided by total adds ("$2–4 per add") was used to price a contested claim, then to argue the user down from the $10 they'd already submitted to $6. The claim lost to a $10 bid. *Trigger:* no winning-bid distribution, no pricing model; never revise the user's own bid downward without one.
- **A platform-wide rate compared a QB with a WR in a 2-QB league.** It recommended keeping a WR with no role over a startable QB. The user overrode it and was right: 29 QBs were rostered across 10 teams. *Trigger:* platform rates are format-relative.
- **A field read by its name.** A roster field labelled like a future keeper value was this season's auction price, and it tilted a trade call. *Trigger:* check a field against a known case first; compute keeper costs from the rule.
- **A raw weekly total in a trade valuation.** One QB's 28-point week was cited against another's 14 in a season-long argument, with a "rushing floor" the stat line contradicted. About 9 of the 28 were long-TD bonuses. The user decomposed it himself. *Trigger:* strip bonuses on both sides; don't assert a trait you haven't pulled.
- **A garbage-time line read as competence.** A backup QB's stat line in a blowout loss was offered as evidence he could start. *Trigger:* read the game before the box score.
- **A team PR page over the platform's own stats.** Target and catch numbers from a team site were wrong; the platform pull in hand had the right ones. *Trigger:* platform data wins for anything it holds.

**Screens and evaluation**

- **The ownership screen missed a stashed breakout.** A WR at about 50% rostered, coming off his second straight 130-yard game and a fresh contract, never surfaced because his owned rate was flat. His started rate had jumped. The user spotted him.
- **The ownership screen missed QB starter changes, four times.** Twice in one 2-QB league a newly named starter sat unrostered while the brief recommended nothing. That kept happening after a rule to screen by depth chart had been written. *Trigger:* print the "starting QBs not rostered here" line every week.
- **A backup dismissed for his empty stat line** after the starter ahead of him was ruled out. *Trigger:* the backup inheriting the job is the target.
- **"Roster count is not depth," three times.** A position was called deep by counting bodies, a trade was declined because an incoming RB would be "the fifth or sixth" (two of the others had no role), and a trade was proposed for a partner's "surplus" WR who was out for the season (a 0.00 projection was already in the pull).
- **The gate applied one way.** A roster spot was held on market level and optionality with no role fact, the exact basis the gate forbids for an add.
- **A rostered/started gap read as a discount.** A heavily rostered, rarely started player was recommended while his GM had said on record his role was moving elsewhere, and the proposed drop played Thursday night. All four gate checks failed at once.
- **An open role taken for a good player.** A "hedge" on a vacated backfield job turned out to be a three-way committee and a player his previous team had just given up on.
- **Season projections on a weekly D/ST call.** Wrong tool.

**Rules and data**

- **"This league has no FAAB."** Written into the skill from an empty bid column in week 1, before any waiver had processed. The league had run FAAB for seven seasons. *Trigger:* check that a mechanism has had a chance to fire.
- **A taxi move recommended for a player who had been active**, in a league whose rule bans that. The platform's setting didn't capture the rule.
- **Platform and league disagreed on the trade deadline** by a week. *Trigger:* say both and have the user check the app.
- **A negative search reported as settled.** Searching one sender address "proved" no old trade emails existed; the platform had used a second address. *Trigger:* say what the search would have missed.
- **A captured row stamped with the run's date** instead of the transaction's own timestamp, in the one file the platform can't reissue. Found because a merged file was 4 bytes off. *Trigger:* date rows from the source timestamp, and treat any byte mismatch on a merge as a lead.
- **A hardcoded file ID died after one write**, because every Drive revision creates a new ID. *Trigger:* resolve files by folder and title.

**Trades and stance (dynasty)**

- **Sold a young injured QB at his low point and paid a premium on top**, on a 4-0 start, when his team's own expectation was "multiple games", not the season. The brief had called the deal defensible. Two trades that afternoon spent nearly all the user's future picks. *Triggers:* read the injury timeline; never take the discount and pay a premium; run the urgency check.
- **Offered the wrong spare QB.** The one the user trusted less on a team-level hunch was out-scoring the one he kept by about 17 points a week, and it likely flipped a result. *Trigger:* offer the asset you value least, ranked on player production.
- **Called a team a seller the day after it bought.** *Trigger:* read the last seven days of trades.
- **Graded a trade as the user going off-plan when an earlier conversation had suggested it.** *Trigger:* write suggested targets into the planner the same day.
- **Stance drifted faster than the triggers.** Push, hold, retool, then "punt this season" came from the trade ideas themselves, while one game out of a playoff spot, and missing the playoffs gained nothing because the user's next first-rounder belonged to another team. *Trigger:* set the stance first, then pick trades that fit it, and ask what a stance actually gains.
- **Paid four players for a bigger name** (redraft). The name was scoring about 10 a game; one of the four outgoing players was scoring about 13. In the next three weeks, two of the outgoing players outscored the incoming star more than four to one. *Trigger:* one line per player, season and last six weeks, before any trade.
- **Dropped the wrong QB for a waiver QB.** A newly named starter went; a backup with no path to starts stayed and was cut the next day anyway. The starter scored about 30 points on Thanksgiving. *Trigger:* the drop is the roster's least useful player.
- **Spent the budget early on low-return claims.** More than half of a season's FAAB went on two claims that returned little, leaving $0 entering the playoffs. *Trigger:* hold about a quarter for the final stretch.
- **Talked out of an unanswered point** in three messages (see "Pushback, pressure and being persuaded" in SKILL.md).

**Lineups (the user's)**

- Started a boom-week player over a healthy, higher-ranked starter whom the planner had named for the open slot.
- Left a game-time decision in the lineup; he was ruled inactive 90 minutes before kickoff.

Neither changed a result, and neither recurred once the trigger was in place. That's what the log is for.
