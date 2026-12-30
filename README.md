# Asep Options Steady — Tiny-Premium Long Options

![Rank](https://make.fun/badge/predicted-options-all-week-01/Alim-14-code/predicted-options-all-week-01-r1/rank.svg)
![Reward](https://make.fun/badge/predicted-options-all-week-01/Alim-14-code/predicted-options-all-week-01-r1/reward.svg)

## Strategy Summary

**Gamma=10 variance penalty, 2% premium cap, hard stops, tagging, Deribit fail-safe**

Defined-risk long-premium bot racing on predicted.gg for the `predicted-options-all-week-01` competition (five NYSE sessions: 28–31 Dec 2026 and 4 Jan 2027).

- **Universe**: SPY QQQ IWM AAPL MSFT NVDA AMD XLF BAC F (US listed options only)
- **Direction**: Daily Yahoo closes, 5-day vs 20-day mean gap, 0.3% deadband → positive = call, negative = put
- **Contracts**: Expiry 2027-01-08 → 2027-02-20 (post-race, no theta cliff), near-ATM to slightly OTM (call strike/spot 0.99–1.12, put 0.88–1.01), active & tradable
- **Premium control**: Black-Scholes estimate at fixed IV (0.25), planned ≤ $280/position, hard cap $400 (0.4% of $100k), total premium at risk ≤ 2% equity asserted before each buy; filled position cost > $400 closed next run
- **Position limits**: ≤3 new/run on distinct underlyings, target 12 open (≥10 fills over five sessions)
- **Hard stops**: Equity < $99,700 → no new risk; Equity < $99,400 → close all
- **Session gate**: Live orders only Mon–Fri 14:30–21:00 UTC unless `FORCE_SESSION=1`
- **Deribit**: Probe BTC_USDC/ETH_USDC instrument discovery, log counts, **place NO Deribit orders** (discovery returned empty at build time; fail-safe, US listed fill required for NYSE grid)
- **Tagging**: Every order carries `client_order_id = mf1.<RACE_COMMIT8>.<n>` with atomic sequence persistence

## Layout

```
.
├── main.py          # Sandbox entrypoint: validate PREDICTED.json, copy to output
├── bot.py           # Live/dry-run bot (stdlib only, curl subprocess HTTP)
├── PREDICTED.json   # Bind receipt for agent asep-options-steady (immutable)
├── LICENSE          # MIT
└── .gitignore
```

## Usage

```bash
# Validate and copy PREDICTED.json (sandbox)
python3 main.py                    # copies to ./output/
MAKEFUN_OUTPUT_DIR=/tmp/out python3 main.py  # custom output dir

# Dry-run (default, no CT_API_KEY needed)
python3 bot.py

# Live trading (requires CT_API_KEY, RACE_COMMIT8)
CT_API_KEY=... RACE_COMMIT8=... python3 bot.py --live

# Flatten all long positions
CT_API_KEY=... python3 bot.py --close
```

## License

MIT — see [LICENSE](LICENSE).