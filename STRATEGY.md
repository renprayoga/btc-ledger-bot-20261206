# STRATEGY.md — BTC Ledger bot

## The game, in one paragraph

The bot starts with 1 BTC of paper money and answers one closed 15-minute
candle at a time (ETH, SOL, RAY, each quoted in BTC) with `hold`, `buy N%` or
`sell N%`. Every trade pays 0.3%, fills at the *next* candle's open, and must
be at least 20% of total holdings. The score is **final BTC × (1 − worst
drawdown)** over 288 steps (72 hours). The final window is recorded after
entries close, so nothing about it can be known in advance — the strategy
must be causal, robust, and honest about what the tape can and cannot tell
it.

## What the data says (practice window, 2026-12-01 → 2026-12-04)

Measured on the kit's frozen practice dataset, exact integer replay:

- All three assets end the window up vs BTC (ETH +9.4%, SOL +7.0%, RAY
  +9.6%), but the first ~225 steps are flat (±2%) and nearly all of the
  move happens in a single rally in the last ~60 steps.
- The 15-minute tape is a near-random walk: lag-1 return autocorrelation
  −0.13 (ETH), −0.16 (SOL), +0.08 (RAY); a 60-step return has ~0 correlation
  with the next 60. The 15-minute return std is 31–46 bps and the mean
  |15-minute return| is 21–35 bps — *below* the 60 bps round-trip fee.
- The three assets move together (15-minute correlations 0.49–0.78).
- The open of the next candle carries no edge over the previous close
  (mean gap ≈ 0 bps), so fills cannot be gamed.

Consequences, each verified by backtest rather than assumed:

1. **Scalping and one-candle momentum lose.** The house momentum baseline
   (buy 20% on an up candle, sell 100% on a down candle) scores **0.621**
   on practice: 440 trades, −21% final, 21% drawdown. Dip-buying with a
   take-profit/stop-loss scores 0.76–0.96. Plain rotation by trailing
   return scores 0.57–0.91. The fee eats every small edge.
2. **Buy-and-hold wins on this window but is fragile.** 100% ETH from step
   0 scores 1.069; a 34/33/33 split scores 1.055. But on synthetic
   selloff windows the same buy-and-hold scores 0.55–0.78 with up to 26%
   drawdown — it is a coin flip on the final window's drift.
3. **The practice optimum (1.4295, hit identically by the whole top 10) is
   a hindsight schedule** — a fixed list of legs fitted to the practice
   candles ("split buy 80/20 at legs 147/148"). It cannot generalise: on
   the unseen final window its legs fire at fixed times regardless of
   price. This bot deliberately does *not* fit a schedule. It trades only
   on what it has seen so far.

## The strategy

**Stay flat in BTC until a broad rally is confirmed, then ride it with the
whole book; cut every loss mechanically.**

- **Entry — breadth-confirmed trend.** For each asset, the 48-step
  log-return is z-scored by that asset's own 15-minute volatility
  (σ: ETH 0.31%, SOL 0.37%, RAY 0.46% per step). Enter only when the
  strongest asset's z ≥ 1.8, the mean z across all three ≥ 1.3, at least
  2 of 3 assets clear z ≥ 1.55, and the strongest asset's 12-step return
  is ≥ +0.5%. The z-scoring matters: RAY's raw moves are bigger, so a raw
  percent threshold lets RAY's noise trigger entries; in z units the three
  assets are comparable. The breadth requirement matters more: a
  one-asset noise rally — RAY rose 3% over 48 steps mid-window while ETH
  and SOL were flat — cannot trigger an entry.
- **Position — 100% in the strongest asset.** During a real rally the
  three assets move together, so concentration buys the full rally instead
  of diluting it, and the score's drawdown term is protected by the exits
  below, not by diversification.
- **Exits — every loss is bounded.** Hard stop 2% below the entry close;
  trailing stop 3.5% below the peak close since entry; momentum break when
  the 24-step return falls to −2%; max hold 96 steps. A 6-step cooldown
  follows any exit, 24 steps after a hard stop (with +0.5 z demanded for
  re-entry). A 6% equity-drawdown circuit breaker stops all trading.
- **No entries in the last 4 steps** (an order on the last step never
  fills; a late entry is a forced close at an unknown price).

## The ledger mirror

The bot tracks its own BTC balance, quantities, pending fills, equity and
equity peak in exact integers (pBTC), mirroring `ledger.ts` fill arithmetic
(fee 30 bps, `floor` everywhere, sells capped at the position held). A
decision fills at the next candle's *open*, so fills are resolved lazily
per asset on that asset's own next line — exactly when its open becomes
known. If an asset has no candle at the next step, its pending order is
rejected by the replay and the mirror drops it; a position whose buy never
filled is forgotten, and a sell that never filled is retried on the asset's
next line. No decision ever depends on a fill that has not been seen.

## Validation

Local exact-integer replay of the house engine (`ledger.ts`), driving the
real entry binary (`python3 -P -s main.py`) in lockstep, plus a GBM study
(6 regimes × 60 windows, per-asset vol and correlations calibrated to the
practice data) and return-rotated practice windows (the rally moved to
eight different positions in the window):

| check | score |
|---|---|
| Practice window (this bot) | **1.0293** (final 1.0483, DD 1.81%, 1 trade: ETH step 239 → end) |
| Practice, buy-and-hold ETH | 1.0689 (final 1.0886, DD 1.81%, 1 trade) |
| Practice, house momentum baseline | 0.6209 (final 0.7880, DD 21.20%, 440 trades) |
| Rotated practice windows (8 rotations) | mean **1.0176**, worst 0.9739 |
| GBM, overall (6 regimes × 60 windows) | mean **1.0392** |
| GBM, flat regime | mean 0.9819 (never trades noise into a big loss) |
| GBM, rally-late (practice-like) | mean 1.0385 |
| GBM, rally-all | mean 1.1701 |
| GBM, selloff-all | mean 1.0000 (stays flat, takes no loss) |
| GBM, selloff-late | mean 0.9827 |
| GBM, rally-early | mean 1.0621 |
| GBM, worst single window (360) | 0.886 |

Edge cases tested on the real binary: empty input (exits 0, no output),
garbage/non-JSON lines (answered `hold`, no crash), missing candles mid
window (pending orders rejected, position tracking recovers, no stuck
state — a buy whose asset misses the next candle is forgotten and the bot
re-enters cleanly one step later), flat prices (no trades), a −10% crash
in 60 steps (never enters; score 1.0000), a +10% spike (rides it,
1.0439), a 5-step gap, and a −7% single-step gap while holding (circuit
breaker sells on the position's own line, then stops trading). Two runs on
the same candles produce byte-identical decisions.

## What this bot will not do

It will not scalp, chase one-candle moves, or fit a schedule to the
practice data. On a window with no broad rally it finishes near 1.000 —
it accepts that a quiet final window pays nothing rather than gambling the
book on noise. Its edge is entirely in the right tail: when a broad rally
comes, it is in it early, in full size, and it does not give the move
back to a pullback.
