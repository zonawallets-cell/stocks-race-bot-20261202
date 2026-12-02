# Strategy notes — stocks-race-24h-20261202-0400

## What the bot does
Causal breakout trend bot, pure stdlib Python, integer math only, no clock,
no randomness. Per asset (NVDAX, QQQX, SPYX, TSLAX):
- **Entry:** close breaks above its highest close of the previous 60 bars
  (Donchian breakout) AND 60-bar momentum > +0.20%. Buys $150 slices, up to
  4 slices per asset, >= 5 bars apart (breakout pyramid).
- **Scale-out:** at +3.0% gain, sell one third of the position.
- **Exit:** 1.0% trailing stop from the peak close since entry, or a
  momentum reversal (60-bar momentum < -0.40%). First exit sells half;
  the rest exits on a further 0.50% fall or the same reversal.
- **Guards:** no new entries after bar 1400; 5-bar cooldown after a full
  exit; buys capped by cash on hand and the 50%-of-equity weight cap;
  max slippage 500 bps.

## Tricks adopted from the live dev leaderboard (observable values only)
- Hourly / 60-minute momentum as the trend signal (top rows use it).
- Breakout pyramid sizing (add slices while the breakout confirms).
- ~100 bps trailing stops (top rows use 100–120 bps).
- The top-2 rows (+$82.70, +$51.20) are exact-DP dev-window schedules:
  dev-window memorisation that likely transfers poorly to the unseen live
  window. Deliberately NOT imitated; this bot trades a robust causal
  trend instead.

## What did not work (tested on the dev window, rejected)
- Fast EMA(8/21) cross trend-following: -$21, 79 trades — 1-minute closes
  are too noisy; whipsaw + 42 bps round-trip costs eat every move.
- 15/30-min momentum scalps: -$7 to -$18 standalone — short-horizon
  momentum does not persist after costs.
- Mean-reversion dip-buying sleeve: never fired profitably; overnight
  ranges are too small vs costs.
- Tight take-profit ladder (sell 1/3 at +1.2%/+2.4%): caps the upside of
  the one big daily trend; only a wide +3.0% scale-out helps.

## Local dev-window grade (kit harness model, offline backtest)
- Net PnL **+$17.50**, 32 trades, max drawdown 1.3%, fees $4.75.
- Live top-20 line at build time: +$15.20 (rank 20), rank 1 +$82.70,
  rank 3 +$22.80. This entry clears the line with ~$2.30 margin and the
  20-trade guardrail with 12 trades to spare.
- Split-half check: the strategy's profit comes from the US-session rally
  (first half +$24.46 standalone); the second half standalone loses
  (-$14.42) because fresh capital mid-rally buys the top — an artifact of
  the artificial split, not of the full run (full-run second half is
  roughly flat). The live window is a different day; the same structural
  pattern (flat overnight, US-session trend) is what the strategy bets on.
