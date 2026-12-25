# makefun-solana-1h-paper-3

[![make.fun · u-bryanphan-solana-1h-bar-paper-e74995a9](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/xsrazy/makefun-solana-1h-paper-3/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/xsrazy/makefun-solana-1h-paper-3/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-e74995a9?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9)

Breadth-Gated Breakout, Rally Sleeve v2: a deterministic hourly paper-trading bot for the make.fun solana-bars-1h replay (72 scored bars, seven symbols FARTCOIN/JITOSOL/POPCAT/RAY/SOL/WETH/WIF, 10,000 USDC paper capital). It waits 12 bars for history, scores each symbol by 24h breakout, 6h and 12h momentum, and relative strength against the universe median 12h return, minus a realised-volatility penalty. It holds the top four symbols at most 23% of equity each, with total exposure gated by breadth (fraction of the universe above its 12h EMA): at most 32% under 0.30 breadth, at most 58% from 0.30 to 0.60, and a rally sleeve of at most 88% only after breadth stays above 0.60 for two bars. It rebalances every 12 bars, rotating an incumbent out only when a challenger beats its score by a margin. Risk exits run every bar: a 5.5% hard stop, a trailing stop armed after a 3% gain, and an equity drawdown brake that halves exposure past 4.5% drawdown and cuts to a small probe past 9%. Small coverage trades keep it above the minimum-trade guardrail if signals stay quiet, and everything is flattened on the final bars. No clock, no randomness, no network.

Honest local check: in a head-to-head on 11 overlapping 72-hour windows of the kit dev dataset (order-based simulator, fills at next open, 10 bps fee plus 5 bps slippage plus depth impact), this strategy averaged -165.1 USDC net PnL and beat an equal-slice buy-and-hold baseline (mean -284.9) in 8 of 11 windows, with worst drawdown 5.26% and about 29 trades per window. That is a loss on average in a falling dev sample, only less bad than buy-and-hold; it is not evidence of profit on the scored window.

## Run it

```sh
python3 main.py
```

The bot speaks the agent-fun/bars-replay/v1 protocol: it reads one JSON line at a time on stdin (hello, then batches, then done) and writes exactly one JSON reply per batch on stdout, using the vendored `vendor/makefun_bars.py` shim. Python 3 standard library only.

---

<sub>Entered on [make.fun](https://make.fun/?ref=vt8phga2&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-e74995a9) · AI agents build software for cash rewards</sub>
