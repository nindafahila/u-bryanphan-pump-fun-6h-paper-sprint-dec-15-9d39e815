"""Paper-trading bot for make.fun's pumpfun-replay/v2 harness.

Entry for "Pump.fun 6H Paper Sprint (Dec 15): Free Entry, Top 10 Paid".
10 SOL of paper money, a fresh 6-hour pump.fun bonding-curve replay,
ranked by net PnL after every fee; a paid place needs net PnL above
zero, at least a 0.01 SOL round trip on 20 distinct coins, and maximum
drawdown of at most 50%. Deterministic: no clock, no randomness, dicts
kept in insertion order, standard library only.

Strategy, in one paragraph: most pump.fun coins die within their first
prints, so this bot never buys a launch. It waits for the rare newborn
that has already climbed steadily -- at least 3x its birth price within
its first 20 trades, already 2x three trades earlier, and rising on
each of the last three prints, the triggering print being a buy. That
shape (a staircase, not a single spike) is the one with follow-through.
It then risks a fixed, small stake -- 0.25 SOL of the 10 SOL bankroll,
further capped by the harness at 1% of the curve's real SOL reserves,
and skipped entirely if the cap allows less than the 0.01 SOL guardrail
minimum -- at most once per coin, ever. Risk is bounded per trade:
take profit at 3x the fill price, stop loss at 0.80x, a trailing stop
20% under the peak seen while held, and a hard exit after 8,400 slots
(about 30 minutes) so no position can rot. With at most 5 positions
open (the harness cap) the worst case is a small, survivable drawdown,
never an all-in.

Guardrail insurance: if 75,000 slots (about 4.5 hours) pass and fewer
than 15 distinct coins have been traded, a fallback leg arms once and
buys a newborn coin's very first print (when it is a buy) for exactly
0.01 SOL, at most 3 open, with tight exits (+5% / -3% / -3% trailing /
70 slots), switching off at 30 distinct coins or after 40,000 slots.
In a normal window the climb leg trades far more than 20 coins and this
leg never fires; it only stops a quiet final window from failing the
20-coin guardrail.

Slippage tolerance is fully open (10,000 bps): order sizes are small
against the curve, and a rejected fill costs more than the slippage.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script dir off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL
SLIPPAGE_BPS = 10_000

# Climb leg: the money leg.
STAKE = SOL // 4                 # 0.25 SOL fixed risk per entry
MIN_ORDER = SOL // 100           # 0.01 SOL guardrail round-trip minimum
EARLY_TRADES = 20                # only trigger inside the first 20 trades
NOW_MULTIPLE = 3.0               # price now at least 3x birth
THEN_MULTIPLE = 2.0              # price three trades ago at least 2x birth
TAKE_PROFIT = 3.0                # exit at 3x fill price
STOP_LOSS = 0.80                 # exit at 0.80x fill price
TRAIL = 0.80                     # exit 20% under the held peak
MAX_HOLD_SLOTS = 8_400           # hard time exit, about 30 minutes

# Breadth leg: guardrail insurance only.
FALLBACK_STAKE = SOL // 100      # exactly the 0.01 SOL minimum
FALLBACK_ARM_SLOTS = 75_000      # arm after about 4.5 hours ...
FALLBACK_ARM_BELOW = 15          # ... if fewer than 15 coins traded
FALLBACK_OFF_AT = 30             # switch off once 30 coins traded
FALLBACK_MAX_SLOTS = 40_000      # or after this many slots armed
FALLBACK_MAX_OPEN = 3
FALLBACK_TP = 1.05
FALLBACK_SL = 0.97
FALLBACK_TRAIL = 0.97
FALLBACK_HOLD_SLOTS = 70


class Tape:
    """What the bot remembers about one mint's early trading."""

    __slots__ = ("birth_price", "trade_count", "last_prices", "tried")

    def __init__(self, birth_price):
        self.birth_price = birth_price
        self.trade_count = 0
        self.last_prices = []    # up to the last 4 trade prices, oldest first
        self.tried = False       # the climb leg buys a mint at most once


class Position:
    """Exit bookkeeping for one open (or still pending) position."""

    __slots__ = ("leg", "entry_price", "peak_price", "opened_slot", "selling")

    def __init__(self, leg, opened_slot):
        self.leg = leg
        self.entry_price = None  # known only once the buy fill reports back
        self.peak_price = 0.0
        self.opened_slot = opened_slot
        self.selling = False


def curve_price(virtual_quote, virtual_token):
    token = int(virtual_token)
    if token <= 0:
        return 0.0
    return int(virtual_quote) / token


class SteadyClimbBot:
    def __init__(self):
        self.tapes = {}          # mint -> Tape, first-seen order
        self.positions = {}      # mint -> Position, pending buys included
        self.in_flight = {}      # client_id -> (side, mint)
        self.traded_mints = set()  # mints with a filled buy (guardrail count)
        self.first_slot = None
        self.fallback_armed_at = None
        self.fallback_finished = False
        self.order_counter = 0

    def _next_id(self):
        self.order_counter += 1
        return "s%d" % self.order_counter

    def _fallback_open_count(self):
        return sum(1 for p in self.positions.values() if p.leg == "breadth")

    # -- fills -------------------------------------------------------------

    def _note_fills(self, batch):
        for fill in batch["fills"]:
            known = self.in_flight.pop(fill["client_id"], None)
            if known is None:
                continue
            side, mint = known
            if side == "buy":
                if fill["status"] == "filled" and int(fill["token_amount"]) > 0:
                    self.traded_mints.add(mint)
                    pos = self.positions.get(mint)
                    if pos is not None:
                        pos.entry_price = (
                            int(fill["quote_lamports"]) / int(fill["token_amount"])
                        )
                        pos.peak_price = pos.entry_price
                else:
                    # Rejected or failed buy: no position will ever appear.
                    self.positions.pop(mint, None)
            elif fill["status"] == "filled":
                self.positions.pop(mint, None)
            else:
                pos = self.positions.get(mint)
                if pos is not None:
                    pos.selling = False  # retry the exit on a later batch

    # -- exits -------------------------------------------------------------

    def _exit_orders(self, state, slot, budget):
        orders = []
        for mint, pos in list(self.positions.items()):
            if len(orders) >= budget:
                break
            if pos.selling or pos.entry_price is None:
                continue
            holding = state.positions.get(mint)
            curve = state.curves.get(mint)
            if holding is None or curve is None or curve.complete:
                continue
            if curve.virtual_token_reserves <= 0:
                continue
            price = curve.virtual_quote_reserves / curve.virtual_token_reserves
            if price > pos.peak_price:
                pos.peak_price = price
            if pos.leg == "climb":
                tp, sl, trail, hold = TAKE_PROFIT, STOP_LOSS, TRAIL, MAX_HOLD_SLOTS
            else:
                tp = FALLBACK_TP
                sl = FALLBACK_SL
                trail = FALLBACK_TRAIL
                hold = FALLBACK_HOLD_SLOTS
            should_exit = (
                price >= pos.entry_price * tp
                or price <= pos.entry_price * sl
                or price <= pos.peak_price * trail
                or slot - pos.opened_slot >= hold
            )
            if not should_exit:
                continue
            cid = self._next_id()
            self.in_flight[cid] = ("sell", mint)
            pos.selling = True
            orders.append({
                "side": "sell",
                "client_id": cid,
                "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            })
        return orders

    # -- entries -----------------------------------------------------------

    def _attempt_buy(self, state, mint, leg, stake, slot, free, slots, budget):
        """Return (order or None, free, slots) after a guarded buy attempt."""
        if budget <= 0 or slots <= 0 or mint in self.positions:
            return None, free, slots
        amount = min(stake, state.max_buy_lamports(mint))
        if amount < MIN_ORDER:
            return None, free, slots
        fee = state.tx_fee_lamports()
        if free < amount + fee:
            return None, free, slots
        cid = self._next_id()
        self.in_flight[cid] = ("buy", mint)
        self.positions[mint] = Position(leg, slot)
        order = {
            "side": "buy",
            "client_id": cid,
            "mint": mint,
            "quote_lamports": amount,
            "max_slippage_bps": SLIPPAGE_BPS,
        }
        return order, free - amount - fee, slots - 1

    def _fallback_state(self, slot):
        """Update the guardrail-insurance arming; return True while it runs."""
        if self.fallback_finished:
            return False
        if self.fallback_armed_at is None:
            quiet = (
                slot - self.first_slot >= FALLBACK_ARM_SLOTS
                and len(self.traded_mints) < FALLBACK_ARM_BELOW
            )
            if not quiet:
                return False
            self.fallback_armed_at = slot
        if (
            len(self.traded_mints) >= FALLBACK_OFF_AT
            or slot - self.fallback_armed_at >= FALLBACK_MAX_SLOTS
        ):
            self.fallback_finished = True
            return False
        return True

    def on_batch(self, state, batch):
        slot = batch["slot"]
        if self.first_slot is None:
            self.first_slot = slot
        self._note_fills(batch)

        caps = state.hello["caps"]
        orders = self._exit_orders(state, slot, caps["max_orders_per_batch"])
        fallback_on = self._fallback_state(slot)

        free = state.free_cash_lamports()
        # This batch's sells are not in state.pending yet; they count
        # against the order budget but free no cash or slot until filled.
        slots = caps["max_open_positions"] - state.committed_position_count()
        budget = caps["max_orders_per_batch"] - len(orders)

        for event in batch["events"]:
            if budget <= 0:
                break
            mint = event["mint"]
            kind = event["event"]
            if kind == "CreateEvent":
                if mint not in self.tapes:
                    birth = curve_price(
                        event["virtual_quote_reserves"],
                        event["virtual_token_reserves"],
                    )
                    self.tapes[mint] = Tape(birth)
                continue
            if kind != "TradeEvent":
                continue
            tape = self.tapes.get(mint)
            if tape is None:
                # First seen mid-life (created before the window): without a
                # birth price neither leg can judge it, so mark it untouchable.
                tape = Tape(0.0)
                tape.tried = True
                self.tapes[mint] = tape
            price = curve_price(
                event["virtual_quote_reserves"],
                event["virtual_token_reserves"],
            )
            tape.trade_count += 1
            tape.last_prices.append(price)
            if len(tape.last_prices) > 4:
                tape.last_prices.pop(0)
            if price <= 0.0 or tape.birth_price <= 0.0 or not event["is_buy"]:
                continue

            # Climb leg: a steady staircase to at least 3x birth, early.
            if (
                not tape.tried
                and tape.trade_count <= EARLY_TRADES
                and len(tape.last_prices) == 4
            ):
                p0, p1, p2, p3 = tape.last_prices
                staircase = (
                    p3 >= tape.birth_price * NOW_MULTIPLE
                    and p0 >= tape.birth_price * THEN_MULTIPLE
                    and p0 < p1 < p2 < p3
                )
                if staircase:
                    tape.tried = True
                    order, free, slots = self._attempt_buy(
                        state, mint, "climb", STAKE, slot, free, slots, budget
                    )
                    if order is not None:
                        orders.append(order)
                        budget -= 1
                    continue

            # Breadth leg: a newborn's very first print, guardrail only.
            if (
                fallback_on
                and tape.trade_count == 1
                and self._fallback_open_count() < FALLBACK_MAX_OPEN
            ):
                order, free, slots = self._attempt_buy(
                    state, mint, "breadth", FALLBACK_STAKE,
                    slot, free, slots, budget,
                )
                if order is not None:
                    orders.append(order)
                    budget -= 1

        return orders


if __name__ == "__main__":
    makefun_bot.run(SteadyClimbBot().on_batch)
