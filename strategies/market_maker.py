"""Market maker — two-sided GTC quoting on 5-minute crypto updown markets.

Targets the same four assets as latency_arb (SOL, XRP, BTC, ETH) on Polymarket's
5-minute up/down markets, but instead of taking liquidity directionally, this
strategy posts a resting bid AND ask on the UP token of each market and collects
the spread on round-trip fills — paying 0% maker fees instead of the ~taker cost
latency_arb pays on every entry.

Design goals (in priority order):
  1. STRICT gating — a market only gets quoted when every precondition holds.
     Crypto 5m markets are adversarial (informed traders, oracle lag, thin
     books in the closing seconds) — the default state for any market is
     "don't quote it" and a quote must earn its way past every guard below.
  2. Inventory discipline — never let one-sided fills accumulate past the cap;
     skew quotes to encourage rebalancing, suppress the side that would grow
     exposure once the cap is hit.
  3. Resolution-risk awareness — widen progressively into the close, then pull
     outright with a full minute of buffer. A late fill cannot be unwound.
  4. Oracle-lag quote protection — the same Binance-momentum signal latency_arb
     uses to ENTER is reused here as a PULL guard: a fast Binance move means an
     informed trader can hit our stale quote before Polymarket reprices, so we
     pull immediately and requote once the move has been absorbed.

Gate order for each tick (first failing gate wins — and pulls any resting quote):
  market missing/stale/not accepting orders
  -> too early in window (price discovery) / too late (resolution risk)
  -> volatility regime elevated+ or liquidation cascade active
  -> Binance momentum spike (oracle-lag pull guard / cooldown active)
  -> Polymarket mid unavailable or outside the two-sided quoting band
  -> resulting quote fails sanity (bid < ask, both in [0.01, 0.99])
Only once ALL of these clear do we (re)post quotes.
"""
from __future__ import annotations

import asyncio
import time
from typing import Optional

from py_clob_client_v2.clob_types import OrderArgsV2, OrderType

from config import settings
from core.client import get_client
from data.exchange_feed import get_exchange_feed
from data.liquidation_feed import get_liquidation_feed
from data.market_scanner import get_scanner
from data.polymarket_feed import get_polymarket_feed
from monitoring.alerter import get_alerter
from strategies.base import BaseStrategy
from strategies.mm_inventory import MMInventory
from strategies.mm_pricer import MMPricer, Quote
from utils.logger import logger

WINDOW_SECS = 300  # 5-minute updown markets only


class RestingQuote:
    """Tracks the order pair currently resting on the book for one token."""

    __slots__ = ("token_id", "market_id", "bid_id", "ask_id", "bid_price", "ask_price", "fair_value", "posted_at")

    def __init__(self, token_id: str, market_id: str, bid_id: str, ask_id: str, bid_price: float, ask_price: float, fair_value: float):
        self.token_id = token_id
        self.market_id = market_id
        self.bid_id = bid_id
        self.ask_id = ask_id
        self.bid_price = bid_price
        self.ask_price = ask_price
        self.fair_value = fair_value
        self.posted_at = time.time()


class MarketMaker(BaseStrategy):
    """Quotes both sides of 5-minute crypto updown markets for spread income."""

    name = "market_maker"

    MARKET_REFRESH_INTERVAL_SECS = 20.0
    TICK_INTERVAL_SECS = 3.0
    REJECTION_LOG_INTERVAL_SECS = 90.0

    def __init__(self):
        super().__init__()
        self._exchange_feed = get_exchange_feed()
        self._liq_feed = get_liquidation_feed()
        self._scanner = get_scanner()
        self._pm_feed = get_polymarket_feed()
        self._alerter = get_alerter()

        self._assets: list[str] = (
            (["SOL"] if settings.MM_SOL_ENABLED else []) +
            (["XRP"] if settings.MM_XRP_ENABLED else []) +
            (["BTC"] if settings.MM_BTC_ENABLED else []) +
            (["ETH"] if settings.MM_ETH_ENABLED else [])
        )

        self._pricer = MMPricer(
            min_spread=settings.MM_MIN_SPREAD,
            base_spread=settings.MM_BASE_SPREAD,
            max_spread=settings.MM_MAX_SPREAD,
            max_skew=settings.MM_MAX_SKEW,
            widen_before_expiry_secs=settings.MM_WIDEN_BEFORE_EXPIRY_SECS,
            expiry_spread_mult=settings.MM_EXPIRY_SPREAD_MULT,
        )
        self._inventory = MMInventory(self._client, settings.MM_MAX_INVENTORY_USDC)

        self._current_markets: dict[str, Optional[dict]] = {a: None for a in self._assets}
        self._last_market_fetch: dict[str, float] = {a: 0.0 for a in self._assets}
        self._market_window_start: dict[str, int] = {a: 0 for a in self._assets}

        self._resting: dict[str, RestingQuote] = {}          # token_id -> RestingQuote
        self._pulled_until: dict[str, float] = {a: 0.0 for a in self._assets}
        self._last_heartbeat = 0.0

        self._rejection_state: dict[str, dict] = {
            a: {"reason": None, "logged_at": 0.0} for a in self._assets
        }

        self._consec_losses: int = 0
        self._pause_until: float = 0.0
        self._daily_pnl: float = 0.0
        self._last_pnl_reset_day: int = self._today()

        self._startup_ts = time.time()

        logger.info(
            f"MarketMaker config: assets={self._assets} "
            f"quote_size=${settings.MM_QUOTE_SIZE_USDC:.2f} "
            f"inventory_cap=${settings.MM_MAX_INVENTORY_USDC:.2f} "
            f"spread=[{settings.MM_MIN_SPREAD:.2f},{settings.MM_BASE_SPREAD:.2f},{settings.MM_MAX_SPREAD:.2f}] "
            f"warmup={settings.MM_WARMUP_SECS:.0f}s pull_before_expiry={settings.MM_PULL_BEFORE_EXPIRY_SECS:.0f}s"
        )

    # ── Main loop ─────────────────────────────────────────────────────────────

    async def run(self) -> None:
        logger.info("MarketMaker starting")
        if not self._assets:
            logger.warning("MarketMaker: no assets enabled — strategy idle")
        while self._running:
            if self._check_halted():
                await self._pull_all("risk_halted")
                await asyncio.sleep(5)
                continue
            if time.time() < self._pause_until:
                await asyncio.sleep(5)
                continue
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(f"MarketMaker tick error: {exc}")
            await asyncio.sleep(self.TICK_INTERVAL_SECS)

    async def _tick(self) -> None:
        await self._send_heartbeat_if_due()
        await self._refresh_all_markets()
        for asset in self._assets:
            try:
                await self._tick_asset(asset)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(f"MarketMaker tick error [{asset}]: {exc}")

    # ── Heartbeat ─────────────────────────────────────────────────────────────

    async def _send_heartbeat_if_due(self) -> None:
        """Resting GTC orders get auto-cancelled by Polymarket if the API key
        goes quiet — only bother once we actually have something resting."""
        if not self._resting:
            return
        now = time.time()
        if now - self._last_heartbeat < settings.MM_HEARTBEAT_INTERVAL_SECS:
            return
        self._last_heartbeat = now
        try:
            await asyncio.get_running_loop().run_in_executor(None, self._client.post_heartbeat, "")
        except Exception as exc:
            logger.debug(f"MarketMaker heartbeat failed: {exc}")

    # ── Market discovery ──────────────────────────────────────────────────────

    async def _refresh_all_markets(self) -> None:
        now = time.time()
        for asset in self._assets:
            if now - self._last_market_fetch[asset] <= self.MARKET_REFRESH_INTERVAL_SECS:
                continue
            self._last_market_fetch[asset] = now
            market = await self._scanner.get_updown_market_for(asset, 5)
            if market is None:
                continue

            slug = market["slug"]
            try:
                window_start = int(slug.rsplit("-", 1)[-1])
            except (ValueError, IndexError):
                continue

            prev = self._current_markets[asset]
            if prev is not None and prev["slug"] != slug:
                # Window rolled over — any quotes resting on the old token are
                # now on a dead market; drop our bookkeeping (cancel_all at
                # shutdown / Polymarket's own expiry handles the orders).
                self._forget_resting(prev["up_token_id"])
                self._inventory.reset(prev["up_token_id"])

            self._current_markets[asset] = market
            self._market_window_start[asset] = window_start
            self._pm_feed.subscribe([market["up_token_id"], market["down_token_id"]])

    def _seconds_remaining(self, asset: str) -> Optional[float]:
        window_start = self._market_window_start.get(asset, 0)
        if window_start <= 0:
            return None
        return (window_start + WINDOW_SECS) - time.time()

    # ── Per-asset tick ────────────────────────────────────────────────────────

    async def _tick_asset(self, asset: str) -> None:
        market = self._current_markets.get(asset)
        if market is None:
            return

        token_id = market["up_token_id"]
        market_id = market["market"].get("conditionId") or market["market"].get("id", "")

        gate = self._evaluate_gates(asset, market, token_id)
        if gate is not None:
            await self._pull_quote(asset, token_id, gate)
            return

        seconds_remaining = self._seconds_remaining(asset)
        mid = self._reference_mid(token_id)
        vol_ratio = self._exchange_feed.get_vol_ratio(f"{asset}/USDT")
        inv_fraction = self._inventory.inventory_fraction(token_id, mid)

        quote = self._pricer.compute(
            fair_value=mid,
            seconds_remaining=seconds_remaining,
            vol_ratio=vol_ratio,
            inventory_fraction=inv_fraction,
        )
        if not quote.valid:
            await self._pull_quote(asset, token_id, "invalid_quote")
            return

        at_cap_long = self._inventory.exposure_usdc(token_id, mid) >= settings.MM_MAX_INVENTORY_USDC
        at_cap_short = self._inventory.exposure_usdc(token_id, mid) <= -settings.MM_MAX_INVENTORY_USDC

        if not self._needs_requote(token_id, quote):
            return

        await self._requote(asset, market_id, token_id, quote, suppress_bid=at_cap_long, suppress_ask=at_cap_short)

    # ── Gating ────────────────────────────────────────────────────────────────

    def _evaluate_gates(self, asset: str, market: dict, token_id: str) -> Optional[str]:
        """Returns a rejection reason string, or None if every gate passes."""
        now = time.time()

        if not market["market"].get("acceptingOrders", True):
            return "market_not_accepting_orders"

        seconds_remaining = self._seconds_remaining(asset)
        if seconds_remaining is None:
            return "window_unknown"
        elapsed = WINDOW_SECS - seconds_remaining
        if elapsed < settings.MM_WARMUP_SECS:
            return "warmup_price_discovery"
        if seconds_remaining < settings.MM_PULL_BEFORE_EXPIRY_SECS:
            return "resolution_risk_window"

        symbol = f"{asset}/USDT"
        vol_regime = self._exchange_feed.get_vol_regime(symbol)
        if vol_regime in ("high", "crash"):
            return f"vol_regime_{vol_regime}"
        if self._liq_feed.is_cascade_active(asset):
            return "liquidation_cascade"

        if now < self._pulled_until.get(asset, 0.0):
            return "oracle_lag_cooldown"

        momentum = self._exchange_feed.get_momentum(symbol)
        if abs(momentum) >= settings.MM_PULL_MOMENTUM_THRESHOLD:
            self._pulled_until[asset] = now + settings.MM_PULL_COOLDOWN_SECS
            logger.info(
                f"MarketMaker [{asset}]: oracle-lag guard fired "
                f"(momentum={momentum:+.4%} >= {settings.MM_PULL_MOMENTUM_THRESHOLD:.4%}) "
                f"— pulling quotes for {settings.MM_PULL_COOLDOWN_SECS:.0f}s"
            )
            return "oracle_lag_pull"

        mid = self._reference_mid(token_id)
        if mid is None:
            return "no_reference_price"
        if not (settings.MM_MID_PRICE_MIN <= mid <= settings.MM_MID_PRICE_MAX):
            return "mid_outside_quoting_band"

        return None

    def _reference_mid(self, token_id: str) -> Optional[float]:
        """Prefer the live WS mid; it's sub-millisecond and avoids an HTTP
        round trip on every tick. Falls back to the REST midpoint when the
        feed hasn't produced a snapshot yet."""
        mid = self._pm_feed.get_mid(token_id)
        if mid is not None and 0.0 < mid < 1.0:
            return mid
        try:
            mid = self._client.get_midpoint(token_id)
            if mid and 0.0 < mid < 1.0:
                return mid
        except Exception:
            pass
        return None

    # ── Quote lifecycle ───────────────────────────────────────────────────────

    def _needs_requote(self, token_id: str, quote: Quote) -> bool:
        existing = self._resting.get(token_id)
        if existing is None:
            return True
        now = time.time()
        if now - existing.posted_at >= settings.MM_QUOTE_REFRESH_SECS:
            return True
        if abs(quote.fair_value - existing.fair_value) >= settings.MM_REQUOTE_DRIFT:
            return True
        return False

    async def _requote(
        self,
        asset: str,
        market_id: str,
        token_id: str,
        quote: Quote,
        suppress_bid: bool,
        suppress_ask: bool,
    ) -> None:
        if suppress_bid and suppress_ask:
            await self._pull_quote(asset, token_id, "inventory_cap_both_sides")
            return

        await self._cancel_resting(token_id)

        size_usdc = settings.MM_QUOTE_SIZE_USDC
        orders: list[tuple[OrderArgsV2, OrderType]] = []
        sides: list[str] = []

        if not suppress_bid:
            shares = size_usdc / quote.bid if quote.bid > 0 else 0.0
            orders.append((OrderArgsV2(price=quote.bid, size=shares, side="BUY", token_id=token_id), OrderType.GTC))
            sides.append("BUY")
        if not suppress_ask:
            shares = size_usdc / quote.ask if quote.ask > 0 else 0.0
            orders.append((OrderArgsV2(price=quote.ask, size=shares, side="SELL", token_id=token_id), OrderType.GTC))
            sides.append("SELL")

        if not orders:
            return

        for side in sides:
            approved, reason = self._risk.approve_order(side, size_usdc, market_id, self.name)
            if not approved:
                self._log_rejection(asset, f"risk_rejected:{reason}")
                return

        try:
            results = await asyncio.get_running_loop().run_in_executor(
                None, self._client.post_orders_batch, orders
            )
        except Exception as exc:
            logger.warning(f"MarketMaker [{asset}]: post_orders_batch failed: {exc}")
            return

        if not results or len(results) != len(orders):
            logger.warning(f"MarketMaker [{asset}]: unexpected batch result {results!r}")
            return

        ids = [self._extract_order_id(r) for r in results]
        if any(i is None for i in ids):
            logger.warning(f"MarketMaker [{asset}]: missing order id in batch result {results!r}")

        bid_id = ask_id = ""
        idx = 0
        if not suppress_bid:
            bid_id = ids[idx] or ""
            self._risk.record_order_placed(market_id, size_usdc)
            idx += 1
        if not suppress_ask:
            ask_id = ids[idx] or ""
            self._risk.record_order_placed(market_id, size_usdc)

        self._resting[token_id] = RestingQuote(
            token_id=token_id,
            market_id=market_id,
            bid_id=bid_id,
            ask_id=ask_id,
            bid_price=quote.bid if not suppress_bid else 0.0,
            ask_price=quote.ask if not suppress_ask else 0.0,
            fair_value=quote.fair_value,
        )

        logger.info(
            f"MarketMaker [{asset}]: quoted "
            f"{f'BID {quote.bid:.2f}' if not suppress_bid else 'BID(suppressed-cap)'} / "
            f"{f'ASK {quote.ask:.2f}' if not suppress_ask else 'ASK(suppressed-cap)'} "
            f"fair={quote.fair_value:.3f} spread={quote.spread:.3f} "
            f"size=${size_usdc:.2f}/side"
        )

    async def _cancel_resting(self, token_id: str) -> None:
        existing = self._resting.pop(token_id, None)
        if existing is None:
            return
        for order_id, price in ((existing.bid_id, existing.bid_price), (existing.ask_id, existing.ask_price)):
            if not order_id:
                continue
            try:
                await asyncio.get_running_loop().run_in_executor(None, self._client.cancel_order, order_id)
            except Exception as exc:
                logger.debug(f"MarketMaker: cancel {order_id} failed: {exc}")
            self._risk.record_order_cancelled(existing.market_id, settings.MM_QUOTE_SIZE_USDC)

    def _forget_resting(self, token_id: str) -> None:
        """Drop bookkeeping for a token whose market window has rolled over —
        the orders themselves expire with the market; nothing left to cancel."""
        self._resting.pop(token_id, None)

    async def _pull_quote(self, asset: str, token_id: str, reason: str) -> None:
        if token_id in self._resting:
            await self._cancel_resting(token_id)
            logger.info(f"MarketMaker [{asset}]: pulled quotes — reason={reason}")
        self._log_rejection(asset, reason)

    async def _pull_all(self, reason: str) -> None:
        for asset, market in self._current_markets.items():
            if market is not None:
                await self._pull_quote(asset, market["up_token_id"], reason)

    @staticmethod
    def _extract_order_id(result: dict) -> Optional[str]:
        if not isinstance(result, dict):
            return None
        for key in ("id", "orderID", "order_id", "orderId"):
            val = result.get(key)
            if val:
                return str(val)
        return None

    # ── Logging ───────────────────────────────────────────────────────────────

    def _log_rejection(self, asset: str, reason: str) -> None:
        now = time.time()
        state = self._rejection_state.setdefault(asset, {"reason": None, "logged_at": 0.0})
        if state["reason"] != reason:
            state["reason"] = reason
            state["logged_at"] = now
            logger.info(f"MarketMaker [{asset}]: not quoting — reason={reason}")
            return
        if now - state["logged_at"] >= self.REJECTION_LOG_INTERVAL_SECS:
            state["logged_at"] = now
            logger.debug(f"MarketMaker [{asset}]: still not quoting — reason={reason}")

    # ── Loss / pause bookkeeping (driven by heartbeat / external resolver) ────

    def on_realized_pnl(self, pnl: float) -> None:
        """Called when MM inventory resolves (won/lost at market close)."""
        self._maybe_reset_daily()
        self._daily_pnl += pnl
        if pnl < 0:
            self._consec_losses += 1
            logger.info(f"MarketMaker: realized loss {pnl:+.4f} (consecutive={self._consec_losses})")
            if self._consec_losses >= settings.MM_CONSEC_LOSS_PAUSE:
                self._pause_until = time.time() + settings.MM_CONSEC_LOSS_PAUSE_SECS
                logger.warning(
                    f"MarketMaker: CONSEC-LOSS PAUSE — {self._consec_losses} losses, "
                    f"pausing {settings.MM_CONSEC_LOSS_PAUSE_SECS}s"
                )
        else:
            self._consec_losses = 0
            logger.info(f"MarketMaker: realized gain {pnl:+.4f}")

        if self._daily_pnl <= -settings.MM_DAILY_LOSS_CAP_USDC:
            self._pause_until = max(self._pause_until, time.time() + settings.MM_CONSEC_LOSS_PAUSE_SECS)
            logger.warning(
                f"MarketMaker: daily loss cap reached ({self._daily_pnl:.2f} USDC) — pausing"
            )
            asyncio.ensure_future(self._alerter.send(
                f"MarketMaker daily loss cap reached: {self._daily_pnl:.2f} USDC — pausing quoting",
                category="mm_daily_loss_cap",
                cooldown=3600,
            ))

    def _maybe_reset_daily(self) -> None:
        today = self._today()
        if today != self._last_pnl_reset_day:
            self._daily_pnl = 0.0
            self._last_pnl_reset_day = today

    @staticmethod
    def _today() -> int:
        from datetime import datetime
        now = datetime.now()
        return now.year * 10000 + now.month * 100 + now.day
