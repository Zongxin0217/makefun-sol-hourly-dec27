# Hourly SOL Paper Trader

Deterministic paper-trading bot for make.fun `solana-bars-1h` (bars-replay/v1 NDJSON on stdin/stdout, Python standard library only, no network, no randomness, no real funds).

Strategy: rank assets by volatility-adjusted 6/18/36h momentum with an EMA tilt, scale total exposure by breadth, rebalance every 6 bars into the top names with per-name caps, and cut exposure on account drawdown. Orders only from the account state the harness reports; sells never exceed held quantity.

Run: `python3 main.py`
