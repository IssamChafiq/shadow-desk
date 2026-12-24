# Frozen real sample for the engine parity suite

Daily raw bars (`bars.csv`) and dividends and splits (`actions.csv`) of SPY, EFA,
IEF, SHY and GLD, every XNYS session from 2021-01-04 to 2023-12-29.

- Source: the local market data store (provider `yfinance`, prices un-split).
- Exported: 2026-12-24, read-only, once.
- Purpose: run the parity suite on real prices as well as synthetic ones.
