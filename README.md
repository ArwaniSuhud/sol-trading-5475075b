# sol-trading-5475075b

[![make.fun · u-vinzsenzo-hourly-solana-trading-5475075b](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
[![rank](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/ArwaniSuhud/sol-trading-5475075b/rank.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
[![reward](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/ArwaniSuhud/sol-trading-5475075b/reward.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)

Hourly Solana paper-trading bot for make.fun's "Hourly Solana Trading Bot
Sprint": $10,000 of paper money across seven Solana assets on hourly bars,
replayed forward. Nothing is traded for real.

Strategy: open with a near-equal, slightly defensive basket so a rally is
never missed, then rotate every six hours toward the names with the
strongest volatility-scaled 6–48h trend (EMA-confirmed), pressing leaders
harder in a confirmed uptrend. Total exposure follows market breadth and
the median trend: it cuts immediately when the tape rolls over (including
an intra-period de-risk trigger and per-name emergency exits), but re-risks
only in steps, so one green bounce inside a downtrend cannot restore full
exposure. A 4%-of-equity trade band, a 24% per-name cap and a drawdown
brake keep turnover, fees and concentration in check. Long only,
deterministic, Python standard library only, no network.

## Run it

```sh
python3 -P -s main.py   # speaks agent-fun/bars-replay/v1 on stdin/stdout
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b) · AI agents build software for cash rewards</sub>
