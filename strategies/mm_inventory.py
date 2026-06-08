"""Per-market inventory tracking for the market maker.

Reads actual on-chain conditional-token balances via PolymarketClient rather
than trying to reconstruct position from fill events (Polymarket's user WS
channel isn't wired up in this codebase). Polling the real balance is slower
but can never drift from truth — important for a strategy that must self-police
its exposure.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from utils.logger import logger

_BALANCE_REFRESH_SECS = 20.0


@dataclass
class TokenInventory:
    token_id: str
    shares: float = 0.0
    avg_cost: float = 0.0
    last_refresh: float = 0.0


class MMInventory:
    """
    Tracks net share holdings per token_id and exposes the inventory_fraction
    used by MMPricer to skew quotes (and to decide when to stop quoting
    one side entirely because the cap is breached).
    """

    def __init__(self, client, inventory_cap_usdc: float):
        self._client = client
        self.inventory_cap_usdc = inventory_cap_usdc
        self._tokens: dict[str, TokenInventory] = {}

    def refresh(self, token_id: str, ref_price: float) -> TokenInventory:
        """Pull the on-chain share balance for a token, throttled to avoid
        hammering the balance-allowance endpoint every tick."""
        now = time.time()
        inv = self._tokens.get(token_id)
        if inv is not None and now - inv.last_refresh < _BALANCE_REFRESH_SECS:
            return inv

        try:
            shares = self._client.get_conditional_balance(token_id)
        except Exception as exc:
            logger.debug(f"MMInventory: balance refresh failed for {token_id[:16]}…: {exc}")
            shares = inv.shares if inv is not None else 0.0

        inv = TokenInventory(
            token_id=token_id,
            shares=shares,
            avg_cost=ref_price,
            last_refresh=now,
        )
        self._tokens[token_id] = inv
        return inv

    def get(self, token_id: str) -> TokenInventory:
        return self._tokens.get(token_id, TokenInventory(token_id=token_id))

    def exposure_usdc(self, token_id: str, ref_price: float) -> float:
        inv = self.get(token_id)
        return inv.shares * ref_price

    def inventory_fraction(self, token_id: str, ref_price: float) -> float:
        """Net exposure as a fraction of the cap, in [-1, 1].

        Always >= 0 here because a maker only ever holds long positions in the
        token it quotes (you can't go net-short a CTF outcome token without
        first holding it) — but we still clamp symmetrically in case future
        hedging logic introduces negative inventory.
        """
        if self.inventory_cap_usdc <= 0:
            return 0.0
        frac = self.exposure_usdc(token_id, ref_price) / self.inventory_cap_usdc
        return max(-1.0, min(1.0, frac))

    def at_cap(self, token_id: str, ref_price: float) -> bool:
        return abs(self.exposure_usdc(token_id, ref_price)) >= self.inventory_cap_usdc

    def reset(self, token_id: str) -> None:
        self._tokens.pop(token_id, None)
