"""Order placement and lifecycle management. Every order goes through RiskManager."""
from __future__ import annotations

import time
import uuid
from typing import Optional

from py_clob_client_v2.clob_types import (
    OrderArgsV2,
    MarketOrderArgsV2,
    OrderType,
    PartialCreateOrderOptions,
)

from core.client import get_client
from core.risk_manager import get_risk_manager
from database.db import insert_trade, update_trade
from utils.logger import logger
from utils.helpers import round_price


class OrderManager:
    """
    All order placements MUST flow through this class.
    Assertion: risk manager approval is enforced before any network call.
    """

    def __init__(self):
        self._client = get_client()
        self._risk = get_risk_manager()

    def place_limit_order(
        self,
        strategy: str,
        market_id: str,
        token_id: str,
        question: str,
        side: str,        # "BUY" or "SELL"
        price: float,
        size_usdc: float,
        order_type: OrderType = OrderType.GTC,
    ) -> Optional[dict]:
        price = round_price(price)
        shares = size_usdc / price if price > 0 else 0

        approved, reason = self._risk.approve_order(side, size_usdc, market_id, strategy)
        if not approved:
            raise AssertionError(f"RiskManager rejected order: {reason}")

        from config import settings
        if settings.DRY_RUN:
            order_id = f"dry_lmt_{int(time.time() * 1000)}"
            insert_trade(
                trade_id=order_id,
                strategy=strategy,
                market_id=market_id,
                question=question,
                side=side,
                size=shares,
                price=price,
                status="open",
                dry_run=True,
            )
            logger.info(
                f"DRY RUN — limit order {side} {shares:.4f} shares @ {price:.3f} on {market_id}"
            )
            return {"id": order_id, "status": "dry_run"}

        order_args = OrderArgsV2(
            price=price,
            size=shares,
            side=side,
            token_id=token_id,
        )
        options = PartialCreateOrderOptions(tick_size="0.01", neg_risk=False)

        try:
            signed = self._client.client.create_order(order_args, options)
            result = self._client.client.post_order(signed, order_type)
            order_id = result.get("id", str(uuid.uuid4()))
            self._risk.record_order_placed(market_id, size_usdc)
            insert_trade(
                trade_id=order_id,
                strategy=strategy,
                market_id=market_id,
                question=question,
                side=side,
                size=shares,
                price=price,
                status="open",
            )
            logger.info(
                f"Limit order placed: {side} {shares:.4f} shares @ {price:.3f} "
                f"id={order_id} market={market_id[:20]}…"
            )
            return result
        except AssertionError:
            raise
        except Exception as exc:
            error_str = str(exc).lower()
            if "not accepting orders" in error_str:
                logger.warning(f"Market {market_id} not accepting orders — skipping")
                return None
            if (
                "insufficient balance" in error_str
                or "balance is not enough" in error_str
                or "not enough balance" in error_str
            ):
                logger.warning("Insufficient balance for limit order — skipping this trade")
                return None
            if "fok" in error_str and "fully filled" in error_str:
                logger.info(f"FOK order killed (no liquidity) for {market_id[:20]}…")
                return None
            logger.error(f"Limit order placement failed: {exc}")
            return None

    def place_market_order(
        self,
        strategy: str,
        market_id: str,
        token_id: str,
        question: str,
        side: str,
        size_usdc: float,
        price: float = 0.0,
        asset: str = "SOL",
        momentum_at_entry: float | None = None,
        ob_imbalance_at_entry: float | None = None,
        cvd_at_entry: float | None = None,
        trend_slope_at_entry: float | None = None,
        trend_direction_at_entry: str | None = None,
        consec_losses_at_entry: int | None = None,
        timeframe: str | None = None,
        ml_win_prob: float | None = None,
        momentum_delta: float | None = None,
        secs_since_trend_change: float | None = None,
        prev_trend_direction: str | None = None,
        entry_path: str | None = None,
        consec_wins: int | None = None,
        ob_at_queue_time: float | None = None,
        cross_asset_agree: int | None = None,
        asset_range_15m: float | None = None,
        direction: str | None = None,
        window_slug: str = "",
    ) -> Optional[dict]:
        """FOK market order for latency-sensitive entries."""
        if size_usdc < 1.0:
            logger.info(f"Order skipped — size ${size_usdc:.2f} below Polymarket $1 minimum ({market_id[:20]}…)")
            return None

        approved, reason = self._risk.approve_order(side, size_usdc, market_id, strategy)
        if not approved:
            raise AssertionError(f"RiskManager rejected order: {reason}")

        from config import settings

        _trade_kwargs = dict(
            strategy=strategy,
            market_id=market_id,
            question=question,
            side=side,
            asset=asset,
            momentum_at_entry=momentum_at_entry,
            ob_imbalance_at_entry=ob_imbalance_at_entry,
            cvd_at_entry=cvd_at_entry,
            trend_slope_at_entry=trend_slope_at_entry,
            trend_direction_at_entry=trend_direction_at_entry,
            consec_losses_at_entry=consec_losses_at_entry,
            timeframe=timeframe,
            ml_win_prob=ml_win_prob,
            momentum_delta=momentum_delta,
            secs_since_trend_change=secs_since_trend_change,
            prev_trend_direction=prev_trend_direction,
            entry_path=entry_path,
            consec_wins=consec_wins,
            ob_at_queue_time=ob_at_queue_time,
            cross_asset_agree=cross_asset_agree,
            asset_range_15m=asset_range_15m,
            direction=direction,
        )

        try:
            if settings.DRY_RUN:
                order_id = f"dry_mkt_{int(time.time() * 1000)}"
                # Fee is 0 bps (confirmed by Polymarket) — shares = size_usdc / ask_price
                _shares = (size_usdc / price) if price > 0 else size_usdc
                _effective_entry = (size_usdc / _shares) if _shares > 0 else price
                insert_trade(
                    trade_id=order_id,
                    size=_shares,
                    price=_effective_entry,
                    fill_price=_effective_entry,
                    status="filled",
                    dry_run=True,
                    **_trade_kwargs,
                )
                logger.info(
                    f"DRY RUN — FOK ${size_usdc:.2f} {side} on {market_id[:20]}… "
                    f"(entry={_effective_entry:.4f} shares={_shares:.4f})"
                )
                return {
                    "id": order_id, "status": "dry_run",
                    "_actual_shares": _shares,
                    "_fill_price": _effective_entry,
                    "_usdc_cost": size_usdc,
                }

            order_args = MarketOrderArgsV2(
                token_id=token_id,
                amount=size_usdc,
                side=side,
            )
            _entry_ts = time.time()
            signed = self._client.client.create_market_order(order_args)
            result = self._client.client.post_order(signed, OrderType.FOK)

            order_id = result.get("id", str(uuid.uuid4()))

            _taker_fill = result.get("takerFillAmount") or result.get("takerAmount")
            _maker_fill = result.get("makerFillAmount") or result.get("makerAmount")
            _actual_usdc_paid = 0.0
            _fill_from_trades = 0.0
            if _taker_fill is not None:
                # For BUY FOK: takerFillAmount = conditional tokens received (base units ÷ 1e6)
                actual_shares = int(str(_taker_fill).split(".")[0]) / 1_000_000
                # makerFillAmount = USDC deducted from wallet (base units ÷ 1e6) — includes fees
                if _maker_fill is not None:
                    _actual_usdc_paid = int(str(_maker_fill).split(".")[0]) / 1_000_000
            else:
                # takerFillAmount absent — query authenticated get_trades() endpoint.
                # after= must be in SECONDS (not ms). Sleep 1.5s first for API indexing lag.
                # fill_price = size_usdc / actual_shares gives exact weighted average.
                actual_shares = 0.0
                _fill_from_trades = 0.0
                try:
                    time.sleep(1.5)
                    from py_clob_client_v2.clob_types import TradeParams as _TP
                    _trades = self._client.client.get_trades(
                        _TP(asset_id=token_id, after=int(_entry_ts - 3)),
                        only_first_page=True,
                    )
                    for _t in _trades:
                        _mt_raw = float(_t.get("match_time", 0) or 0)
                        _mt = _mt_raw / 1000 if _mt_raw > 1e12 else _mt_raw
                        if _mt >= _entry_ts - 3:
                            actual_shares = float(_t.get("size", 0) or 0)
                            if actual_shares > 0:
                                _fill_from_trades = size_usdc / actual_shares
                                logger.info(
                                    f"BUY fill from get_trades(): {actual_shares:.6f} shares "
                                    f"@ {_fill_from_trades:.4f} avg (delta={_mt - _entry_ts:+.1f}s)"
                                )
                            break
                except Exception as _ge:
                    logger.warning(f"BUY get_trades lookup failed: {_ge}")

                if actual_shares <= 0:
                    actual_shares = (size_usdc / price) if price > 0 else size_usdc
                    logger.warning(
                        f"takerFillAmount missing, get_trades no match — using mid-price estimate "
                        f"({actual_shares:.4f} shares)"
                    )

            if _actual_usdc_paid > 0 and actual_shares > 0:
                fill_price = _actual_usdc_paid / actual_shares
            elif _fill_from_trades > 0:
                fill_price = _fill_from_trades
            else:
                fill_price = (size_usdc / actual_shares) if actual_shares > 0 else price

            # Use actual USDC paid when makerFillAmount is available; else intended amount
            _usdc_cost = _actual_usdc_paid if _actual_usdc_paid > 0 else size_usdc

            self._risk.record_order_placed(market_id, size_usdc)
            insert_trade(
                trade_id=order_id,
                size=actual_shares,
                price=fill_price,
                fill_price=fill_price,
                status="filled",
                dry_run=False,
                usdc_cost=_usdc_cost,
                **_trade_kwargs,
            )
            logger.info(
                f"Market order filled: {side} {actual_shares:.4f} shares @ {fill_price:.4f} "
                f"(${_usdc_cost:.2f} actual) id={order_id} market={market_id[:20]}…"
            )
            return {
                **(result or {}),
                "_actual_shares": actual_shares,
                "_fill_price": fill_price,
                "_usdc_cost": _usdc_cost,
            }

        except AssertionError:
            raise
        except Exception as exc:
            error_str = str(exc).lower()
            if "fok" in error_str and "fully filled" in error_str:
                logger.info(f"FOK order killed (no liquidity) for {market_id[:20]}…")
                return None
            if "not accepting orders" in error_str:
                logger.warning(f"Market {market_id} not accepting orders — skipping")
                return None
            if (
                "insufficient balance" in error_str
                or "not enough balance" in error_str
                or "balance is not enough" in error_str
            ):
                logger.warning("Insufficient balance for market order — skipping this trade")
                return None
            logger.error(f"Market order failed: {exc}")
            return None

    def place_exit_sell(self, token_id: str, shares: float) -> Optional[float]:
        """Sell shares to close a live position (trail_stop / stop_loss exits).

        Returns:
          float > 0  — sell filled; value is actual USDC-per-share fill price.
          0.0        — sell filled but fill price not captured; caller uses mid.
          None       — sell not executed; caller must leave position open for resolver.

        Queries actual on-chain conditional balance first to avoid 'not enough
        balance' CLOB errors caused by takerFillAmount imprecision at entry.

        Does NOT write a new trade record; the existing BUY row is updated
        by portfolio.close_position() / close_trade_by_market_id().
        """
        from config import settings
        if settings.DRY_RUN:
            return 0.0  # success with no real fill price; caller falls back to mid

        # Query actual on-chain balance — avoids "not enough balance" when
        # pos.size slightly overestimates due to takerFillAmount precision.
        actual_shares = shares
        try:
            clob_balance = self._client.get_conditional_balance(token_id)
            if clob_balance > 0:
                actual_shares = clob_balance
            else:
                logger.warning(
                    f"Exit sell skipped: CLOB balance=0 for {token_id[:20]}… "
                    f"— tokens may have auto-redeemed; letting resolver handle"
                )
                return None  # let resolver close at real $0/$1 outcome
        except Exception as _bal_err:
            logger.warning(
                f"get_conditional_balance failed: {_bal_err} — "
                f"using pos.size={shares:.4f}"
            )

        try:
            order_args = MarketOrderArgsV2(
                token_id=token_id,
                amount=actual_shares,
                side="SELL",
            )
            _sell_ts = time.time()
            signed = self._client.client.create_market_order(order_args)
            result = self._client.client.post_order(signed, OrderType.FOK)

            # Primary: get_trades() — sleep 2s first so Polymarket indexes the fill.
            # after= must be in SECONDS (not ms).
            fill_price = 0.0
            tx_hash = ""
            from py_clob_client_v2.clob_types import TradeParams as _TP

            def _query_sell_trades() -> tuple[float, str]:
                try:
                    _trades = self._client.client.get_trades(
                        _TP(asset_id=token_id, after=int(_sell_ts - 10)),
                        only_first_page=True,
                    )
                    for _t in _trades:
                        _mt_raw = float(_t.get("match_time", 0) or 0)
                        _mt = _mt_raw / 1000 if _mt_raw > 1e12 else _mt_raw
                        if _mt >= _sell_ts - 10:
                            return float(_t.get("price", 0.0)), _t.get("transaction_hash", "")
                except Exception as _ge:
                    logger.warning(f"get_trades fill lookup failed: {_ge}")
                return 0.0, ""

            time.sleep(2.0)
            fill_price, tx_hash = _query_sell_trades()

            # Retry once more if still not found (Polymarket indexing lag)
            if fill_price == 0.0:
                time.sleep(2.0)
                fill_price, tx_hash = _query_sell_trades()

            if fill_price > 0:
                logger.info(
                    f"Exit SELL fill from get_trades(): {fill_price:.4f} "
                    f"tx={tx_hash[:16]}… (delta={time.time() - _sell_ts:+.1f}s)"
                )

            # Fallback: takerFillAmount from post_order response.
            # For SELL FOK, takerFillAmount = USDC received (base units ÷ 1e6).
            if fill_price == 0.0 and isinstance(result, dict):
                _taker_fill = result.get("takerFillAmount") or result.get("takerAmount")
                if _taker_fill is not None:
                    usdc_received = int(str(_taker_fill).split(".")[0]) / 1_000_000
                    fill_price = usdc_received / actual_shares if actual_shares > 0 else 0.0
                    logger.info(
                        f"Exit SELL fill from takerFillAmount: {fill_price:.4f} "
                        f"(usdc_received={usdc_received:.4f})"
                    )
                else:
                    logger.warning(
                        f"Exit SELL fill price not captured for {token_id[:20]}… "
                        f"— PnL will use mid price as fallback"
                    )

            logger.info(
                f"Exit SELL: {actual_shares:.4f} shares of {token_id[:20]}… "
                f"fill={fill_price:.4f} (pos.size={shares:.4f})"
                + (f" tx={tx_hash[:16]}…" if tx_hash else "")
            )
            return fill_price

        except Exception as exc:
            error_str = str(exc).lower()
            if "not accepting orders" in error_str:
                logger.warning(
                    f"Market not accepting SELL for {token_id[:20]}… "
                    f"— tokens will auto-redeem at resolution"
                )
            elif "fok" in error_str and "fully filled" in error_str:
                logger.warning(
                    f"Exit SELL killed — no buy-side liquidity for {token_id[:20]}…"
                )
            elif "insufficient" in error_str or "not enough" in error_str:
                logger.warning(f"Exit SELL balance issue for {token_id[:20]}…: {exc}")
            else:
                logger.error(f"Exit SELL failed for {token_id[:20]}…: {exc}")
            return None

    def cancel_order(self, order_id: str, market_id: str, size_usdc: float) -> bool:
        try:
            self._client.cancel_order(order_id)
            self._risk.record_order_cancelled(market_id, size_usdc)
            update_trade(order_id, fill_price=0.0, pnl=0.0, status="cancelled")
            logger.info(f"Order {order_id} cancelled")
            return True
        except Exception as exc:
            logger.error(f"cancel_order {order_id} failed: {exc}")
            return False

    def cancel_all(self) -> None:
        self._client.cancel_all_orders()

    def record_fill(self, order_id: str, fill_price: float, pnl: float) -> None:
        update_trade(order_id, fill_price=fill_price, pnl=pnl, status="filled")
        self._risk.record_fill(pnl)


# Singleton
_order_manager: Optional[OrderManager] = None


def get_order_manager() -> OrderManager:
    global _order_manager
    if _order_manager is None:
        _order_manager = OrderManager()
    return _order_manager
