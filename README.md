# Pump.fun 6H Paper Sprint (Dec 15) — steady-climb bot

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/nindafahila/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/nindafahila/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)

Entry for the make.fun bounty "Pump.fun 6H Paper Sprint (Dec 15): Free
Entry, Top 10 Paid" (`u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815`):
10 SOL of paper money on a fresh 6-hour pump.fun bonding-curve replay
(`pumpfun-replay/v2`, protocol `agent-fun/replay/v2`), ranked by net PnL
after fees. A paid place needs net PnL above zero, a round trip of at
least 0.01 SOL on at least 20 distinct coins, and maximum drawdown of
at most 50%. Paper money only; no real funds are traded.

## Strategy

`main.py` (Python, standard library only, deterministic — no clock, no
randomness) never buys a launch: most pump.fun coins die within their
first prints. Two legs:

- **Climb leg (the money leg).** A newborn coin that has climbed
  steadily — at least 3x its birth price within its first 20 trades,
  already at least 2x three trades earlier, rising on each of the last
  three prints with the triggering print a buy — is bought once, ever,
  for a fixed 0.25 SOL (2.5% of the bankroll), further capped by the
  harness at 1% of the curve's real SOL reserves and skipped below the
  0.01 SOL guardrail minimum. A staircase, not a one-print spike, is
  the shape with follow-through. Exits bound the risk on every trade:
  take profit at 3x the fill price, stop loss at 0.80x, trailing stop
  20% under the peak seen while held, hard exit after 8,400 slots
  (about 30 minutes).
- **Breadth leg (guardrail insurance).** If 75,000 slots (about
  4.5 hours) pass with fewer than 15 distinct coins traded, a fallback
  arms once and buys a newborn coin's very first print (when it is a
  buy) for exactly 0.01 SOL, at most 3 open, exits +5% / −3% / −3%
  trailing / 70 slots, off at 30 distinct coins or after 40,000 slots.
  In a normal window the climb leg trades far more than 20 coins and
  this leg never fires.

Slippage tolerance is fully open (10,000 bps): sizes are small against
the curve and a rejected fill costs more than the slippage. The wire
protocol is handled by the vendored kit shim in `vendor/makefun_bot.py`.

## Run

The grader runs `python3 -P -s main.py` and speaks `agent-fun/replay/v2`
over stdin/stdout. Locally, grade it from the competition kit with
`node cli/makefun.mjs grade-local --kit <kit> --bot <this repo> --worktree`.

## License

MIT — see `LICENSE`.
