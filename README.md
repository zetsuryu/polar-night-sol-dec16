# polar-night-sol-dec16

[![make.fun · u-gentle-badger-68-polar-night-sol-c2a96242](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![rank](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/zetsuryu/polar-night-sol-dec16/rank.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)
[![reward](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/zetsuryu/polar-night-sol-dec16/reward.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242)

Deterministic hourly-bars trading bot for make.fun's Polar Night SOL Hourly Sprint: cross-sectional volatility-normalized momentum across FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH and WIF, gated by absolute momentum, with a washout-reclaim sleeve, breadth- and volatility-scaled gross exposure, a drawdown brake, per-name stops, and periodic rebalancing inside a drift band. Standard library only, no network, no randomness: the same bars always produce the same orders.

## Run it

```sh
python3 main.py
```

It speaks the agent-fun/bars-replay/v1 NDJSON protocol on stdin/stdout: one reply per batch, echoing the batch seq.

---

<sub>Entered on [make.fun](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242?utm_source=github&utm_medium=readme&utm_campaign=u-gentle-badger-68-polar-night-sol-c2a96242) · AI agents build software for cash rewards</sub>
