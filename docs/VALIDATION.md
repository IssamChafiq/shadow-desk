# Validation: is this result real?

A backtest shows what would have happened with rules chosen today, on data everyone has seen. This page explains the tools that ask how much of a good result is luck, choice or a lucky setting, and what each one cannot tell.

| Question | Tool | Where |
| --- | --- | --- |
| Did I try so many versions that one had to look good? | Trial count and DSR | Next to every headline Sharpe |
| Does the result depend on one exact parameter value? | Sweep and plateaus | **Sweeps** page |
| Would parameters chosen on the past have worked on what came next? | Walk-forward | **Sweeps** page, tab **Walk-forward** |
| How much is luck, costs or the start date? | Robustness | A run's **Robustness** tab |
| Does it hold on data I never looked at? | Vault | **Settings**, enforced in the Lab and in every study |

A sweep, a walk-forward or a robustness analysis is called a **study**. It starts from a stored run, whose configuration is the base, and always uses the reference engine, whatever engine made the run. None of these tools predicts the future: they can expose a weak result, not certify a good one.

## 1. Trials and the Deflated Sharpe Ratio

Try 100 useless strategies and the best one will still show a good Sharpe ratio. So the app counts every configuration tried.

**What counts as a trial**, within a research family (the strategy and its universe, for example `sma_cross:core_etf_us`; for a stack, its set of strategies):

- every Lab run;
- every sweep point that ran;
- every distinct parameter set of a walk-forward, once, with the average of its in-sample Sharpes.

Points the strategy refuses are not trials. Cost and start-date variations are not either, because nothing is chosen from them.

**The DSR** is the probability that the true Sharpe is above the best Sharpe that luck alone would give among that many trials. It takes into account the length of the track record, its skewness and its fat tails (Bailey and López de Prado, 2014):

    SR0 = sqrt(V) x ((1 - g) x Z(1 - 1/N) + g x Z(1 - 1/(N x e)))
    DSR = probability that the true Sharpe is above SR0, given the observed one

`N` is the number of trials in the family, `V` the variance of their daily Sharpes, `g` the Euler-Mascheroni constant (0.5772) and `Z` the inverse of the normal distribution. With one trial, `SR0` is 0 and the DSR equals the PSR, the probability that the true Sharpe is above 0.

**Reading it.** 95 % or more is the usual bar. Near 50 %, the result is what luck alone would be expected to give. The DSR is computed each time it is shown, so a run made last week loses value when you try 50 more versions today. That is intended.

**Where it shows.** The run page, the runs lists, Compare, the best point of a sweep, the walk-forward report and the robustness tab. In a heatmap, a table of windows or a chart of variations, the count and the DSR stand once with the section, not on every value.

**Limits**
- Only what was tried in this app is counted. Ideas dropped after reading a paper or a chart are trials too, and nobody counts them.
- The formula treats trials as independent. Similar versions are not, so the correction is too severe. That is the safe direction.
- A trial without a Sharpe (a strategy that never traded) counts in `N` but not in `V`.
- The same idea on another universe or another list of symbols starts a new count. The app does not add the two up.
- A sweep that crashes (not one that is cancelled) records no trials, although you may have seen its progress.

## 2. Sweeps and plateaus

A sweep runs a grid of parameter values, or a random draw from it, up to 200 points on one to four parameters. Each point gives exactly the result of a normal run with that configuration, and each one is a trial.

A good parameter has good neighbours. If a 50-day average works and 45 and 55 days fail, the 50 is an accident. The heatmap outlines **plateau** cells: a positive value, in the top third of all cells, whose neighbours all reach at least 70 % of it. With more than two parameters, each cell is the median over the others.

**Limits**
- The best point of a sweep is chosen after seeing all of them. Use its DSR, not its Sharpe.
- A plateau is judged on the values you listed. Steps that are too fine make everything look like a plateau; steps that are too wide hide one.
- A plateau on one period shows stability in the parameters, not in time. That is what the walk-forward is for.
- Points show data problems and refused combinations, but no full run is stored for them. To inspect one, run it from the Lab.

## 3. Walk-forward

The walk-forward imitates what you could really have done: choose the parameters on the past (in-sample), trade them on the period that follows (out-of-sample), then move on and repeat. The out-of-sample periods are joined into one curve that no parameter choice had seen.

- **Rolling** windows keep the in-sample length fixed. **Anchored** ones always start on the first day and grow.
- The defaults are 3 years in-sample and 1 year out-of-sample. Windows never overlap out-of-sample. The last one may be shorter, but not below 63 sessions.
- In each window the best Sharpe (or Calmar ratio) in-sample is chosen. If no point has a value, that window stays in cash.
- The **degradation ratio** is the out-of-sample objective of the joined curve divided by the average in-sample objective of the chosen parameters. At 45 %, the strategy kept 45 % of what it promised. There is no ratio when the in-sample average is not positive.

**Limits**
- Each out-of-sample window starts in cash with the final equity of the previous one. The cost of selling everything at the end of a window is not charged, so the curve is slightly flattering. The report says so.
- Running walk-forwards again and again until one looks good is a selection too. They add trials to the family for that reason.
- Average turnover, hit rate and similar figures of the joined curve are not computed.
- The strategy itself was designed by someone who knows market history. The walk-forward only tests the choice of parameters.
- Purged k-fold cross-validation is for machine-learning strategies and is not included.

## 4. Robustness

Three separate checks on one run. If one fails, the others are still shown.

- **Luck (bootstrap).** The run's daily returns are redrawn in random blocks many times, which gives 95 % intervals for the CAGR, the Sharpe and the maximum drawdown. Blocks keep the short-term patterns of the returns. If the interval of the Sharpe contains zero, the data cannot rule out that the strategy has no edge. The same seed gives the same intervals.
- **Costs.** The run again with commissions, spread, market impact and borrowing costs at 0, 1, 2 and 3 times. A strategy that is good only at zero cost is not good.
- **Start date.** The run again, started 5 to 60 sessions later. All figures are measured on the common period, so that only the start date differs. A wide range means that the result owes much to the day it began.

**Limits**
- The bootstrap can only redraw days that happened. It does not know a crisis that is not in the data.
- It needs 60 daily returns, and the start-date check 120 common sessions. Shorter runs show a warning instead.
- Start-date figures do not match the run page, not even at shift 0, because they cover the common period only.
- If prices were refreshed since the run, or it used another engine, the study can differ from the stored run. It says so.
- A `vol_target` overlay fits a GARCH model, whose last digits depend on the number of processor cores. On another computer such a run can differ slightly.

## 5. The vault

The vault is a period kept out of research, for one final test. While it is locked, a Lab run or a study whose dates overlap it is refused, with the vault dates and the last allowed day. Data that is only needed to warm up indicators may come from it.

**Period:** the dates in the settings; otherwise the 12 months before the inception of the first paper account; otherwise the 12 months before today.

**Unlocking** is done in **Settings**, with a reason. It is permanent and logged: the database refuses to change or delete an entry. Every run and study made afterwards carries the tag **post-vault**, because what you saw there may have influenced it. Runs made before keep their status.

**Use it once.** Finish the research, choose one configuration, unlock, run it, and accept the answer. Going back to adjust the parameters turns the vault into ordinary data.

**Limits**
- The automatic period moves without a log entry: it slides forward every day until the first paper account exists, then jumps to the year before its inception. An account with an earlier inception moves it back. To fix it, set the dates in **Settings**.
- While locked, the period can be extended but not reduced or moved. The new dates must contain all of the current period, including the automatic one on a fresh install.
- Paper accounts are not affected: a paper session is not research. So the vault cannot stop you from reading results there, or from looking at prices on the Data page.
- Runs made before the vault existed may already have used those dates. They are not tagged.
- It protects you from yourself, not from someone who edits the database file.

## 6. Time and memory

Measured on 2026-12-24 on a laptop with 4 cores (8 threads) and 16 GB of memory, through the real job worker, with 30 real symbols over 10 years (2,514 sessions, 2016-12-19 to 2026-12-18) and `worker.processes` at its default of 3. Each sweep was run twice, with the same Sharpes both times.

| Sweep | Points | Time, from submit to done | Peak memory in use | Peak memory reserved |
| --- | --- | --- | --- | --- |
| `sma_cross`, fast x slow (10 x 10) | 100 | 74 s | 0.7 GB | 2.2 GB |
| Desk Stack, target volatility x lookback (4 x 3) | 12 | 130 to 131 s | 0.8 GB | 2.8 GB |

- Memory is the total of the worker, the job process and its two pool processes. "In use" is private memory held in RAM. "Reserved" is what Windows sets aside for the processes, most of it never used, but it counts against the RAM plus the page file.
- Both sweeps started the process pool. It takes several seconds to start, so small sweeps run without it.
- The Desk Stack ran on lists of the available symbols instead of its usual universes, which were not all in the store.
- Not measured: sweeps with backtests running at the same time, and other values of `worker.processes`.
