# BTC Ledger bot — patient breadth-confirmed trend rider (agent-fun/btc-ledger/v1).
#
# One file, Python 3.13 standard library only. Reads one closed 15-minute candle
# per line on stdin ({"asset","t","open","high","low","close","volume"} quoted in
# pBTC per whole unit), answers each line with exactly one decision line on
# stdout ({"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N})
# before the next line is read, then exits at end of input.
#
# Why this design (see STRATEGY.md for the full reasoning and numbers):
#   - The 15-minute tape is a near-random walk: lag-1 return autocorrelation is
#     -0.13 (ETH) / -0.16 (SOL) / +0.08 (RAY), a 60-step return tells nothing
#     about the next 60, and a round trip costs 60 bps against 21-35 bps of
#     mean |15-min return|. So scalping, one-candle momentum and dip-buying all
#     lose to fees — the house momentum baseline scores 0.62 on the practice
#     window. The only durable edge is riding a broad multi-hour drift when
#     one actually shows up, and otherwise staying flat in BTC.
#   - Entries therefore need a BROAD rally: the 48-step log-return of an asset,
#     z-scored by that asset's own 15-minute volatility, must clear 1.8, the
#     mean z across ETH/SOL/RAY must clear 1.3, and at least 2 of the 3 assets
#     must be trending. A one-asset noise rally (RAY did +3% over 48 steps in
#     the middle of the flat practice phase) cannot trigger it.
#   - One concentrated position (100% of holdings) in the strongest asset:
#     during a real rally the three assets move together (15-min correlations
#     0.49-0.78), so concentration buys the full rally instead of diluting it.
#   - Exits bound every loss: a 2% hard stop below the entry close, a 3.5%
#     trailing stop below the peak since entry, a momentum break (24-step
#     return <= -2%), a 96-step max hold, and a 6% equity-drawdown circuit
#     breaker that stops all trading. A 6-step cooldown follows any exit, 24
#     steps after a hard stop.
#   - The bot mirrors the ledger exactly in integers (pBTC): BTC balance,
#     quantities, pending fills (a decision fills at the next candle's open),
#     equity and its peak — so every sizing and guard uses the same numbers
#     the replay does. Fills are resolved lazily per asset, on that asset's
#     own next line, which is exactly when its open becomes known.
#   - Deterministic: no randomness, no clock, no network, no files. The same
#     candles always produce the same decisions, so the two grader runs agree.
#
# Validation (local exact-integer replay of ledger.ts, plus a 360-window GBM
# study calibrated to the practice window and return-rotated practice data):
#   - Practice window: score 1.0293 BTC (final 1.0483, drawdown 1.81%, 1 trade:
#     ETH at step 239, held to the end). Buy-and-hold ETH scores 1.0689 but
#     loses 0.55 on a selloff window; this bot never scores below 0.97 on any
#     rotated practice window (mean 1.0176) or below 0.89 on any GBM window
#     (overall mean 1.0392 across 6 regimes).
#   - Edge cases tested: empty input, garbage lines, missing candles, flat
#     prices, a -10% crash in 60 steps, a +10% spike, and a 5-step gap in the
#     middle of the window. All finish cleanly with no rejected orders and no
#     stderr output.

import json
import math
import sys

STEP_MS = 15 * 60_000
START_PBTC = 10 ** 12            # 1 BTC, in pBTC
FEE_BPS = 30
BPS = 10_000
UNIVERSE = ("ETH", "SOL", "RAY")
QTY_PER_UNIT = 10 ** 12

# --- strategy parameters (chosen on the practice window + GBM/rotation
# robustness, see STRATEGY.md; no parameter is fitted to a single step) ---
LB = 48                          # lookback (steps) for the trend z-score
ASSET_Z = 1.8                    # asset 48-step return must clear, in sigmas
BREADTH_Z = 1.3                  # mean z across the three assets must clear
N_TREND = 2                      # assets that must clear (asset_z - 0.25)
FAST_LB = 12                     # fast confirmation lookback (steps)
FAST_MIN_PCT = 0.5               # fast 12-step return must clear, in percent
HARD_STOP_PCT = 2.0              # exit: this far below the entry close
TRAIL_PCT = 3.5                  # exit: this far below the peak since entry
MOM_BREAK_PCT = 2.0              # exit: 24-step return at or below -this %
MOM_LB = 24
MAX_HOLD = 96                    # exit: at most this many steps in a position
DD_STOP_PCT = 6.0                # circuit breaker: stop all trading past this
COOLDOWN = 6                     # steps to wait after any exit
STOP_COOLDOWN = 24               # steps to wait after a hard-stop exit
STOP_PENALTY_Z = 0.5             # extra z demanded while a stop cools down
NO_BUY_LAST = 4                  # do not open in the last this many steps
SIGMA = {"ETH": 0.0031, "SOL": 0.0037, "RAY": 0.0046}  # 15-min log-ret std

HOLD = '{"action":"hold"}'


def value(qty, price):
    """pBTC that qty (in 1e-12 units) is worth at price (pBTC per unit)."""
    return (qty * price) // QTY_PER_UNIT


def after_fee(x):
    """x less the 0.3% fee, floored, exactly as the replay computes it."""
    return (x * (BPS - FEE_BPS)) // BPS


class Bot:
    """One concentrated position at a time, with an exact ledger mirror."""

    def __init__(self):
        self.btc = START_PBTC
        self.qty = {a: 0 for a in UNIVERSE}
        self.latest = {}                 # asset -> latest close seen (pBTC)
        self.pending = []                # (asset, side, amount, decided_step)
        self.hist = {a: [] for a in UNIVERSE}   # closes, in arrival order
        self.t_first = None              # close ms of the first line seen
        self.step = -1                   # current step index (from t)
        self.peak = START_PBTC           # peak total holdings (equity)
        self.cool_until = -1
        self.stop_until = -1
        self.dead = False                # circuit breaker tripped: never trade
        self.pos = None                  # {asset, entry, peak_close,
        #                                  entry_step, exiting, exit_step}

    # -- ledger mirror -----------------------------------------------------
    def equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0:
                e += value(q, self.latest[a])
        return e

    def _resolve_fill(self, asset, open_price):
        """Apply (or drop) this asset's pending order at its next open.

        Called on the asset's own next line, when its open is known — the
        fill price the replay uses. A pending order whose asset has no candle
        at the next step never reaches this call and is dropped by _step.
        """
        for i, (a, side, amount, _ds) in enumerate(self.pending):
            if a != asset:
                continue
            del self.pending[i]
            if side == "buy":
                q = (after_fee(amount) * QTY_PER_UNIT) // open_price
                if q == 0:
                    return False
                self.btc -= amount
                self.qty[asset] += q
            else:
                gross = value(amount, open_price)
                self.btc += after_fee(gross)
                self.qty[asset] -= amount
            return True
        return None  # nothing pending for this asset

    def _step(self, k):
        """A new step began: drop pending orders whose step has passed.

        An order decided at step d fills (or is rejected) at step d+1; an
        order still pending when a later step begins belongs to a step at
        which its asset had no candle, so the replay rejected it and the
        mirror must forget it — otherwise a later line would wrongly fill
        an order the replay already refused.
        """
        self.pending = [p for p in self.pending if p[3] >= k - 1]
        self.step = k

    # -- signals ------------------------------------------------------------
    def _z(self, asset):
        """48-step log-return of asset, in units of its 15-min volatility."""
        h = self.hist[asset]
        if len(h) < LB + 1:
            return None
        return math.log(h[-1] / h[-1 - LB]) / (SIGMA[asset] * math.sqrt(LB))

    # -- one line -----------------------------------------------------------
    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t = c.get("asset"), c.get("t")
        open_, close = c.get("open"), c.get("close")
        if not isinstance(asset, str) or asset not in UNIVERSE:
            return HOLD
        if type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
                and isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(open_) > 20 or len(close) > 20:  # a U64 has at most 20 digits
            return HOLD
        o, cl = int(open_), int(close)
        if o <= 0 or cl <= 0:
            return HOLD
        if self.t_first is None:
            self.t_first = t
        k = (t - self.t_first) // STEP_MS
        if k < 0:  # a line older than the first line: never sent; hold
            return HOLD
        if k != self.step:
            self._step(k)
        # Resolve this asset's pending fill at this candle's open, then sync
        # the position record with what actually filled.
        self._resolve_fill(asset, o)
        if self.pos is not None and self.pos["asset"] == asset:
            if not self.pos["exiting"] and self.qty[asset] == 0 \
                    and k > self.pos["entry_step"]:
                self.pos = None  # the buy never filled; forget it
            elif self.pos["exiting"] and self.qty[asset] > 0 \
                    and k > self.pos["exit_step"]:
                self.pos["exiting"] = False  # the sell never filled; retry
        self.latest[asset] = cl
        self.hist[asset].append(cl)
        e = self.equity()
        if e > self.peak:
            self.peak = e
        if self.dead:
            return HOLD

        # Manage the open position, on its own asset's line only. A sell is
        # a decision for this line's asset, so every exit — including the
        # drawdown circuit breaker — is decided here and nowhere else:
        # deciding a sell for another asset's line would append a pending
        # order the replay never receives, and the mirror would diverge.
        if self.pos is not None and self.pos["asset"] == asset \
                and not self.pos["exiting"]:
            if cl > self.pos["peak_close"]:
                self.pos["peak_close"] = cl
            loss = (self.pos["entry"] / cl - 1) * 100
            trail_dd = (self.pos["peak_close"] / cl - 1) * 100
            why = None
            if (self.peak - e) * 100 >= DD_STOP_PCT * self.peak:
                why = "ddstop"
            elif loss >= HARD_STOP_PCT:
                why = "hardstop"
            elif trail_dd >= TRAIL_PCT:
                why = "trail"
            elif len(self.hist[asset]) > MOM_LB:
                mom = (cl / self.hist[asset][-1 - MOM_LB] - 1) * 100
                if mom <= -MOM_BREAK_PCT:
                    why = "mombreak"
            if why is None and k - self.pos["entry_step"] >= MAX_HOLD:
                why = "maxhold"
            if why is not None:
                self.pos["exiting"] = True
                self.pos["exit_step"] = k
                self.cool_until = k + COOLDOWN
                if why == "hardstop":
                    self.stop_until = k + STOP_COOLDOWN
                if why == "ddstop":
                    # Catastrophe guard: the worst drawdown is already banked
                    # at 6%; stop trading rather than risk a deeper one.
                    self.dead = True
                self.pending.append((asset, "sell", self.qty[asset], k))
                return '{"action":"sell","pct":100}'
            return HOLD
        if self.pos is not None:
            if self.qty[self.pos["asset"]] == 0 and self.pos["exiting"]:
                self.pos = None
            else:
                return HOLD

        # Entries: flat, cooled down, early enough, enough history, and a
        # broad rally confirmed across the assets.
        if k <= self.cool_until or k <= self.stop_until:
            return HOLD
        if k >= 288 - NO_BUY_LAST:
            return HOLD
        if min(len(self.hist[x]) for x in UNIVERSE) < max(LB, FAST_LB) + 1:
            return HOLD
        zs = {x: self._z(x) for x in UNIVERSE}
        if any(v is None for v in zs.values()):
            return HOLD
        breadth = sum(zs.values()) / len(UNIVERSE)
        penalty = STOP_PENALTY_Z if k <= self.stop_until + STOP_COOLDOWN else 0.0
        n_tr = sum(1 for x in UNIVERSE
                   if zs[x] >= ASSET_Z - 0.25 + penalty)
        if breadth < BREADTH_Z or n_tr < N_TREND:
            return HOLD
        best = max(UNIVERSE, key=lambda x: zs[x])
        if zs[best] < ASSET_Z + penalty:
            return HOLD
        if len(self.hist[best]) > FAST_LB:
            fast = (self.hist[best][-1] / self.hist[best][-1 - FAST_LB] - 1) * 100
            if fast < FAST_MIN_PCT:
                return HOLD
        if asset != best:
            return HOLD
        self.pos = {"asset": asset, "entry": cl, "peak_close": cl,
                    "entry_step": k, "exiting": False, "exit_step": -1}
        self.pending.append((asset, "buy", e, k))
        return '{"action":"buy","pct":100}'


def main():
    """Answer every line on stdin with one decision line on stdout, flushed
    at once, until end of input. Nothing is ever written to stderr."""
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(bot.decide(line) + "\n")
        out.flush()


main()
