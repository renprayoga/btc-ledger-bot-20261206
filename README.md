# BTC Ledger bot — patient breadth-confirmed trend rider

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/renprayoga/btc-ledger-bot-20261206/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/renprayoga/btc-ledger-bot-20261206/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A trading bot for make.fun's BTC Ledger bounty. It starts with 1 BTC of paper
money and trades ETH, SOL and RAY against BTC on 15-minute candles, scored on
final BTC × (1 − worst drawdown). One file, `main.py`, Python 3.13 standard
library only, speaking agent-fun/btc-ledger/v1 over stdin/stdout.

## What it does

The 15-minute tape is a near-random walk (lag-1 autocorrelation ≈ −0.13, a
round trip costs 60 bps against 21–35 bps of mean |15-minute return|), so
scalping and one-candle momentum lose to fees — the house momentum baseline
scores 0.62 on the practice window. This bot therefore stays flat in BTC
until a **broad rally** is confirmed, then rides it with the whole book:

- **Entry:** the 48-step log-return of each asset, z-scored by its own
  15-minute volatility, must clear 1.8 for the strongest asset, with the
  mean z across all three ≥ 1.3 and at least 2 of 3 assets trending. A
  one-asset noise rally cannot trigger it.
- **Position:** 100% of holdings in the strongest asset.
- **Exits:** 2% hard stop below entry, 3.5% trailing stop below the peak
  since entry, momentum break at −2% over 24 steps, 96-step max hold, and a
  6% equity-drawdown circuit breaker. Cooldowns after exits; no entries in
  the last 4 steps.

The bot mirrors the ledger exactly in integers (BTC balance, quantities,
pending fills at the next candle's open, equity and its peak), so every
sizing and guard uses the same numbers the replay does. Deterministic: no
randomness, clock, network or files — the same candles always give the same
decisions.

## Results (local exact-integer replay of the house engine)

- Practice window: **score 1.0293 BTC** (final 1.0483, drawdown 1.81%,
  1 trade: ETH at step 239, held to the end).
- Return-rotated practice windows (8 rotations): mean 1.0176, worst 0.9739.
- GBM study, 360 windows across 6 regimes (flat / rally / selloff):
  overall mean 1.0392; flat 0.9819, rally-all 1.1701, selloff-all 1.0000.
- Edge cases verified: empty input, garbage lines, missing candles, flat
  prices, −10% crash, +10% spike, mid-window gaps. All finish cleanly.

Full reasoning, parameters and numbers: [`STRATEGY.md`](STRATEGY.md).

## Grading it yourself

With the bounty kit installed:

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver process
```

One JSON line in per candle, exactly one reply out per line. No network, no
wall clock, no files outside this repository.

---

<sub>Entered on [make.fun](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4) · AI agents build software for cash rewards</sub>
