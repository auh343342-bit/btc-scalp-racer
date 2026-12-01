"""Deterministic 100% causal cbBTC/USDC 1-minute scalp racer.

Combines:
1. Impact-aware TWAP-sliced slow trend core (EMA 30/120 with hysteresis,
   Donchian high proximity confirmation, and trailing stop).
2. Deep 15-bar mean-reversion bounce sleeve when flat.
3. Minimal-notional guardrail pacemaker to ensure >= 20 filled trades
   across 240-bar 4-hour race windows with low fee/impact drag.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

BPS = 10_000

# Strategy parameters (100% causal, zero lookahead)
TF_FAST = 30
TF_SLOW = 120
ENTER_BPS = 12.0
EXIT_BPS = -12.0
DONCHIAN_N = 45
NEAR_HI_BPS = 12.0
SLICE_USDC = 112_000_000
MAX_FRAC = 0.95
TRAIL_BPS = 95.0
COOLDOWN_BARS = 20

MR_N = 15
MR_THRESH = -45.0
MR_SIZE = 220_000_000
MR_TP = 30.0
MR_SL = 45.0
MR_HOLD = 20

PACE_TARGET = 22
PACE_HOLD = 2


class ScalpRacer:
    def __init__(self):
        self.symbol = "CBBTC"
        self.min_notional = 100_000_000
        self.max_weight_bps = 10_000
        self.qty_scale = 10**8
        self.closes = []
        self.ef = None
        self.es = None
        self.fills_cnt = 0
        self.core_mode = 0
        self.core_peak = 0.0
        self.mr_entry_p = 0.0
        self.mr_entry_seq = -1
        self.pace_entry_seq = -1
        self.cooldown = -1

    def on_hello(self, state):
        syms = state.hello.get("symbols", [])
        if syms:
            self.symbol = syms[0]["symbol"]
            self.qty_scale = 10 ** int(syms[0]["qty_scale"])
        fees = state.hello.get("fees", {})
        if "min_notional_quote_units" in fees:
            self.min_notional = int(fees["min_notional_quote_units"])
        caps = state.hello.get("caps", {})
        if "max_weight_bps" in caps:
            self.max_weight_bps = int(caps["max_weight_bps"])

    def on_batch(self, state, batch):
        seq = state.seq
        for f in batch.get("fills", []):
            if f.get("status") == "filled" and not str(f.get("client_id", "")).startswith("_"):
                self.fills_cnt += 1
                if f.get("side") == "buy":
                    p = float(int(f["price"])) if "price" in f else float(state.close(self.symbol) or 0)
                    if self.core_peak == 0.0 and p > 0:
                        self.core_peak = p
                    if self.mr_entry_p == -1.0 and p > 0:
                        self.mr_entry_p = p
                        self.mr_entry_seq = seq
                    if self.pace_entry_seq == -2:
                        self.pace_entry_seq = seq

        bar = None
        for b in batch.get("bars", []):
            if b.get("symbol") == self.symbol:
                bar = b
                break
        if bar is None:
            return []

        c = int(bar["c"])
        self.closes.append(c)
        n_obs = len(self.closes)
        eff_fast = min(TF_FAST, max(8, n_obs // 2))
        eff_slow = min(TF_SLOW, max(24, n_obs))
        self.ef = float(c) if self.ef is None else self.ef + (2.0 / (eff_fast + 1)) * (c - self.ef)
        self.es = float(c) if self.es is None else self.es + (2.0 / (eff_slow + 1)) * (c - self.es)

        if state.warming_up:
            return []

        held = state.positions.get(self.symbol)
        qty = held.qty if held is not None else 0
        cash = state.cash
        eq = state.equity

        if qty > 0 and c > self.core_peak:
            self.core_peak = float(c)
        elif qty == 0:
            self.core_peak = 0.0
            self.mr_entry_p = 0.0
            self.pace_entry_seq = -1

        if len(self.closes) < 16:
            return []

        r1 = (c - self.closes[-2]) / self.closes[-2] * BPS
        r5 = (c - self.closes[-6]) / self.closes[-6] * BPS
        r_mr = (c - self.closes[-1 - MR_N]) / self.closes[-1 - MR_N] * BPS if len(self.closes) > MR_N else 0.0
        spread = (self.ef - self.es) / self.es * BPS
        val = state.value(self.symbol, qty, c) if qty > 0 else 0
        hi_n = max(self.closes[-DONCHIAN_N:]) if len(self.closes) >= DONCHIAN_N else max(self.closes)
        near_hi = (hi_n - c) / hi_n * BPS <= NEAR_HI_BPS

        # Trend regime state machine with hysteresis
        if self.core_mode == 0:
            if len(self.closes) >= 30 and spread >= ENTER_BPS and near_hi and seq >= self.cooldown:
                self.core_mode = 1
                self.mr_entry_p = 0.0
                self.pace_entry_seq = -1
        else:
            dd_peak = (self.core_peak - c) / self.core_peak * BPS if self.core_peak > 0 else 0.0
            if spread <= EXIT_BPS or dd_peak >= TRAIL_BPS:
                self.core_mode = 0
                if dd_peak >= TRAIL_BPS:
                    self.cooldown = seq + COOLDOWN_BARS

        min_buy = self.min_notional + 2_000_000
        max_pos_val = min(int(eq * MAX_FRAC), eq * self.max_weight_bps // BPS - 5_000_000)

        # 1. Core Long Mode: TWAP scale-in with low-impact slices
        if self.core_mode == 1:
            if val < max_pos_val - self.min_notional and cash >= min_buy:
                sz = min(cash, max(min_buy, min(SLICE_USDC, max_pos_val - val)))
                if cash - sz < min_buy and cash <= int(SLICE_USDC * 1.65) and val + cash <= max_pos_val:
                    sz = cash
                if sz >= self.min_notional:
                    return [{"side": "buy", "symbol": self.symbol, "notional_quote_units": sz, "max_slippage_bps": 150}]
            # Gentle pace trim-and-rebuy on +r1 ticks if behind on 240-bar pace
            if self.fills_cnt < PACE_TARGET and seq >= 24 and self.fills_cnt < (seq - 10) / 9.5 and qty > 0 and val > 230_000_000 and r1 >= 2.0:
                sq = int(104_000_000 * self.qty_scale / c)
                if 0 < sq < qty and state.value(self.symbol, sq, c) >= self.min_notional + 1_000_000:
                    return [{"side": "sell", "symbol": self.symbol, "qty": sq, "max_slippage_bps": 150}]
            return []

        # 2. Core Exit Mode: TWAP scale-out when holding large core position
        if qty > 0 and self.mr_entry_p <= 0.0 and self.pace_entry_seq < 0:
            if val > int(SLICE_USDC * 2.1):
                sq = int(max(self.min_notional + 5_000_000, int(SLICE_USDC * 1.25)) * self.qty_scale / c)
                if 0 < sq < qty and state.value(self.symbol, qty - sq, c) >= self.min_notional + 5_000_000:
                    return [{"side": "sell", "symbol": self.symbol, "qty": sq, "max_slippage_bps": 200}]
            return [{"side": "sell", "symbol": self.symbol, "qty": qty, "max_slippage_bps": 250}]

        # 3. Deep mean-reversion position exit
        if qty > 0 and self.mr_entry_p > 0.0:
            pnl_bps = (c - self.mr_entry_p) / self.mr_entry_p * BPS
            held_bars = seq - self.mr_entry_seq
            if pnl_bps >= MR_TP or pnl_bps <= -MR_SL or held_bars >= MR_HOLD:
                self.mr_entry_p = 0.0
                return [{"side": "sell", "symbol": self.symbol, "qty": qty, "max_slippage_bps": 200}]
            return []

        # 4. Pacemaker position exit (short 2-bar hold, minimal risk)
        if qty > 0 and self.pace_entry_seq >= 0:
            if seq - self.pace_entry_seq >= PACE_HOLD or r1 <= -8.0 or r1 >= 8.0:
                self.pace_entry_seq = -1
                return [{"side": "sell", "symbol": self.symbol, "qty": qty, "max_slippage_bps": 200}]
            return []

        # 5. Flat: deep MR dip-buy
        if r_mr <= MR_THRESH and r1 >= 0.0 and cash >= min_buy:
            sz = min(cash, max(min_buy, MR_SIZE))
            self.mr_entry_p = -1.0
            return [{"side": "buy", "symbol": self.symbol, "notional_quote_units": sz, "max_slippage_bps": 150}]

        # 6. Flat: minimal-notional pacemaker when behind 240-bar guardrail pace
        if self.fills_cnt < PACE_TARGET and seq >= 18 and self.fills_cnt < (seq - 8) / 9.5 and (r1 >= 1.5 or r5 <= -10.0) and cash >= min_buy:
            self.pace_entry_seq = -2
            return [{"side": "buy", "symbol": self.symbol, "notional_quote_units": self.min_notional + 1_500_000, "max_slippage_bps": 150}]

        return []


if __name__ == "__main__":
    bot = ScalpRacer()
    makefun_bars.run(bot.on_batch, on_hello=bot.on_hello)
