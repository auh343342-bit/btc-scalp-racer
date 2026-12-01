# BTC 1m Scalp Racer

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/auh343342-bit/btc-scalp-racer/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/auh343342-bit/btc-scalp-racer/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

Deterministic, 100% causal 1-minute cbBTC/USDC trading bot in standard-library Python 3.13, built for the [make.fun BTC Scalp Race 4h bounty](https://make.fun/bounty/btc-race-4h-20261201-1000).

## Strategy
- **Impact-Aware TWAP Trend Core:** Slow EMA(30)/EMA(120) regime filter with hysteresis and Donchian breakout confirmation. Scales in and out in low-impact ~$112 slices to cut constant-product DEX price impact by ~85% while keeping drawdown tightly bounded (~1.4% on dev).
- **Deep Mean-Reversion Sleeve:** Captures sharp 15-minute oversold bounces (`<= -45 bps`) with bounce confirmation and fixed TP/SL/time exits.
- **Guardrail Pacemaker:** Minimal-notional (~$101.50) short-hold scalps when needed to guarantee `>= 20` filled orders across any 4-hour market regime without risking large capital.
