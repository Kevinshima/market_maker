"""Fair-value and spread calculation for the 5-minute crypto market maker.

Pure functions / a small stateless calculator — no I/O, no client access.
Keeping pricing logic isolated makes it independently testable and keeps
strategies/market_maker.py focused on orchestration.

Quote formula:
    spread = clamp(base_spread * vol_mult * time_mult, min_spread, max_spread)
    bid = fair_value - spread/2 - skew_adjustment
    ask = fair_value + spread/2 + skew_adjustment

Where:
    fair_value       = Polymarket midpoint (crowd wisdom — the most reliable
                       reference close to resolution; momentum nudges are too
                       noisy to trust as a binary-outcome probability estimate)
    vol_mult         = widens quotes when Binance realized vol is elevated
    time_mult        = widens quotes as the 5m window nears expiry
                       (resolution risk: a late fill can't be rebalanced)
    skew_adjustment  = shifts both quotes against the maker's inventory to
                       encourage rebalancing fills
"""
from __future__ import annotations

from dataclasses import dataclass

TICK_SIZE = 0.01


def round_to_tick(price: float, tick: float = TICK_SIZE) -> float:
    """Round to the nearest valid tick and clamp into the tradeable [0.01, 0.99] range."""
    snapped = round(price / tick) * tick
    return round(min(max(snapped, 0.01), 0.99), 2)


@dataclass
class Quote:
    bid: float
    ask: float
    spread: float
    fair_value: float

    @property
    def valid(self) -> bool:
        return 0.01 <= self.bid < self.ask <= 0.99


class MMPricer:
    """Stateless calculator: (fair_value, market context) -> (bid, ask)."""

    def __init__(
        self,
        min_spread: float,
        base_spread: float,
        max_spread: float,
        max_skew: float,
        widen_before_expiry_secs: float,
        expiry_spread_mult: float,
    ):
        self.min_spread = min_spread
        self.base_spread = base_spread
        self.max_spread = max_spread
        self.max_skew = max_skew
        self.widen_before_expiry_secs = widen_before_expiry_secs
        self.expiry_spread_mult = expiry_spread_mult

    def time_multiplier(self, seconds_remaining: float) -> float:
        """Linearly widen the spread as the window approaches expiry.

        At >= widen_before_expiry_secs remaining: 1.0x (normal).
        At 0s remaining: expiry_spread_mult x.
        Resolution risk rises continuously, not in a step — a smooth ramp
        avoids a quote "cliff" that adverse-selects us right at the threshold.
        """
        if seconds_remaining >= self.widen_before_expiry_secs:
            return 1.0
        if seconds_remaining <= 0:
            return self.expiry_spread_mult
        frac = 1.0 - (seconds_remaining / self.widen_before_expiry_secs)
        return 1.0 + frac * (self.expiry_spread_mult - 1.0)

    def vol_multiplier(self, vol_ratio: float) -> float:
        """Widen quotes when realized volatility is running hot.

        vol_ratio is ExchangeFeed.get_vol_ratio() — short-window/medium-window
        std of log returns. 1.0 = normal. We only ever widen, never tighten
        below 1.0, since a "calm" reading is not a reason to take more risk.
        """
        return max(1.0, vol_ratio)

    def skew_adjustment(self, inventory_fraction: float) -> float:
        """inventory_fraction in [-1, 1]: net position / inventory cap.

        Positive (long YES) -> push both quotes down (lower bid discourages
        more buying, lower ask encourages someone to sell to us / us to sell).
        Negative (short / net NO) -> push both quotes up.
        """
        inventory_fraction = max(-1.0, min(1.0, inventory_fraction))
        return -inventory_fraction * self.max_skew

    def compute(
        self,
        fair_value: float,
        seconds_remaining: float,
        vol_ratio: float,
        inventory_fraction: float,
    ) -> Quote:
        spread = self.base_spread
        spread *= self.time_multiplier(seconds_remaining)
        spread *= self.vol_multiplier(vol_ratio)
        spread = max(self.min_spread, min(self.max_spread, spread))

        skew = self.skew_adjustment(inventory_fraction)

        raw_bid = fair_value - spread / 2.0 + skew
        raw_ask = fair_value + spread / 2.0 + skew

        bid = round_to_tick(raw_bid)
        ask = round_to_tick(raw_ask)

        # Tick rounding can collapse a thin spread onto itself — enforce a
        # minimum one-tick gap so bid < ask always holds.
        if ask <= bid:
            ask = round_to_tick(bid + TICK_SIZE)

        return Quote(bid=bid, ask=ask, spread=spread, fair_value=fair_value)
