# Solana 1H Washout Dip Rotation

[![make.fun](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d.svg)](https://make.fun/c/u-bryanphan-solana-1h-bar-paper-1071b92d)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/oxrhein/sol-1h-paper-dec21/rank.svg)](https://make.fun/c/u-bryanphan-solana-1h-bar-paper-1071b92d)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/oxrhein/sol-1h-paper-dec21/reward.svg)](https://make.fun/c/u-bryanphan-solana-1h-bar-paper-1071b92d)

Deterministic paper-trading bot for make.fun's `solana-bars-1h` template
(`bars-replay/v1`, ranked by net PnL on the forward 72-hour final window).

Strategy: cash by default; buy washouts (down at least 3% over 8 hourly
closes, or close at least 1.5% below the 6-bar EMA) deepest-first at 24%
of equity per name, at most six names. Exits at +3.5% take profit, a 0.8%
trailing stop after +1%, a -6% hard stop, or 24 stale bars; sold names
are benched for 8 bars. A guardrail sleeve of small major round trips
from bar 45 keeps the minimum-trades guardrail satisfied in quiet windows.

Run: `python3 main.py` speaks the bars-replay line protocol on stdin/stdout.
Standard library only; the vendored `vendor/makefun_bars.py` is the kit SDK.
