"""Heartbeat task — keeps API connection alive, auto-cancels orders on disconnect."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Optional, Tuple

import aiohttp

from config import settings
from core.order_manager import get_order_manager
from data.polymarket_feed import get_polymarket_feed
from database import db
from monitoring.alerter import get_alerter
from utils.logger import logger
from utils.helpers import extract_clob_token_ids

_RESOLVED_THRESHOLD = 0.03  # mid <= this -> lost; mid >= (1 - this) -> won


class Heartbeat:
    """
    - Pings the CLOB API every 30 seconds
    - Snapshots PnL to SQLite every 5 minutes
    - Cancels all orders on exit
    """

    PING_INTERVAL      = 30   # API balance check — keep at 30s to avoid rate-limits
    POSITION_INTERVAL  = 10   # stop-loss / take-profit check — 10s cuts slippage ~50%
    SNAPSHOT_INTERVAL  = 300
    RESOLVER_INTERVAL  = 15

    def __init__(self, client, portfolio, risk_manager, latency_arb=None):
        self._client = client
        self._portfolio = portfolio
        self._risk = risk_manager
        self._latency_arb = latency_arb
        self._alerter = get_alerter()
        self._order_manager = get_order_manager()
        self._running = False
        self._last_ping     = 0.0
        self._last_snapshot = 0.0
        self._last_resolve  = 0.0
        self._last_reprice  = 0.0
        self._consec_losses = 0
        self._consec_loss_total = 0.0
        self._last_trade_ts: float = time.time()
        # Trailing exit state: highest price seen since entry, keyed by market_id.
        self._peak_prices: dict[str, float] = {}
        self._pm_feed = get_polymarket_feed()
        # Tracks market_ids where place_exit_sell is in flight — resolver skips these
        self._being_exited: set[str] = set()

    async def run(self) -> None:
        self._running = True
        logger.info("Heartbeat started")
        _price_queue = self._pm_feed.get_price_queue()

        while self._running:
            # When positions are open, wake immediately on any Polymarket WS
            # price event so trail stops fire at the actual breach price rather
            # than up to POSITION_INTERVAL seconds later.
            if self._portfolio.all_positions():
                try:
                    await asyncio.wait_for(
                        _price_queue.get(), timeout=self.POSITION_INTERVAL
                    )
                    # Drain accumulated events — one check covers all of them
                    while not _price_queue.empty():
                        try:
                            _price_queue.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                except asyncio.TimeoutError:
                    pass  # no WS event in 10s — run safety-net check anyway
            else:
                await asyncio.sleep(self.POSITION_INTERVAL)

            try:
                await self._ping()
                await self._maybe_reprice_positions()
                await self._maybe_manage_latency_positions()
                await self._maybe_snapshot()
                await self._maybe_resolve_positions()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f"Heartbeat error: {exc}")

    async def _ping(self) -> None:
        now = time.time()
        if now - self._last_ping < self.PING_INTERVAL:
            return
        self._last_ping = now
        loop = asyncio.get_event_loop()
        try:
            await asyncio.wait_for(
                loop.run_in_executor(None, self._client.get_balance),
                timeout=10.0,
            )
        except Exception as exc:
            logger.debug(f"Heartbeat ping failed: {exc}")

    async def _maybe_snapshot(self) -> None:
        now = time.time()
        if now - self._last_snapshot < self.SNAPSHOT_INTERVAL:
            return
        self._last_snapshot = now

        daily_pnl = self._risk.get_daily_pnl()
        cumulative_pnl = self._risk.get_cumulative_pnl()
        open_value = self._portfolio.total_value()

        db.insert_pnl_snapshot(
            daily_pnl=daily_pnl,
            cumulative_pnl=cumulative_pnl,
            open_value=open_value,
        )
        if open_value > 0 or daily_pnl != 0.0 or cumulative_pnl != 0.0:
            logger.info(
                f"PnL snapshot: daily={daily_pnl:.2f} cumulative={cumulative_pnl:.2f} "
                f"open_value={open_value:.2f}"
            )
        else:
            logger.debug(
                f"PnL snapshot: daily={daily_pnl:.2f} cumulative={cumulative_pnl:.2f} "
                f"open_value={open_value:.2f}"
            )

        cap = settings.DAILY_LOSS_CAP_USDC
        if daily_pnl < 0:
            loss_pct = abs(daily_pnl) / cap if cap > 0 else 0
            if loss_pct >= 1.0:
                await self._alerter.daily_loss_cap_hit(daily_pnl, cap)
            elif loss_pct >= 0.8:
                await self._alerter.daily_loss_warning(daily_pnl, cap)

        hours_silent = (now - self._last_trade_ts) / 3600
        if hours_silent >= 48:
            await self._alerter.no_trades_warning(hours_silent)

    async def _maybe_reprice_positions(self) -> None:
        interval = 30
        now = time.time()
        if now - self._last_reprice < interval:
            return
        self._last_reprice = now

        if not self._portfolio.all_positions():
            return

        loop = asyncio.get_event_loop()
        try:
            await asyncio.wait_for(
                loop.run_in_executor(None, self._portfolio.update_prices),
                timeout=15.0,
            )
        except asyncio.TimeoutError:
            logger.debug("_maybe_reprice_positions timed out")

    async def _maybe_manage_latency_positions(self) -> None:
        """Trailing-stop exits for open latency_arb positions."""
        if not settings.LAB_EXIT_ENABLED:
            return

        loop = asyncio.get_event_loop()
        now = time.time()
        for pos in list(self._portfolio.all_positions()):
            if pos.strategy != "latency_arb":
                continue

            # Let position breathe for 30s before checking exits
            if now - pos.opened_at < 30:
                continue

            _prev_price = pos.current_price
            current_price = pos.current_price
            if pos.token_id:
                ws_mid = self._pm_feed.get_mid(pos.token_id)
                if ws_mid is not None and ws_mid > 0:
                    current_price = ws_mid
                    pos.current_price = current_price
                else:
                    try:
                        live_mid = await asyncio.wait_for(
                            loop.run_in_executor(
                                None, self._client.get_midpoint, pos.token_id
                            ),
                            timeout=4.0,
                        )
                        if live_mid is not None and float(live_mid) > 0:
                            current_price = float(live_mid)
                            pos.current_price = current_price
                    except Exception:
                        pass

            if not current_price or current_price <= 0:
                continue

            # Sync live price to DB whenever it changed so dashboard stays current
            if current_price != _prev_price:
                try:
                    db.upsert_position(
                        market_id=pos.market_id,
                        token_id=pos.token_id or "",
                        question=pos.question,
                        strategy=pos.strategy,
                        side=pos.side,
                        size=pos.size,
                        entry_price=pos.entry_price,
                        current_price=current_price,
                        metadata_json=pos.metadata_json or "",
                    )
                except Exception:
                    pass

            entry = pos.entry_price
            meta = self._load_position_meta(pos.metadata_json)
            timeframe = str(meta.get("timeframe") or "5m")
            asset = str(meta.get("asset") or "SOL")

            entry_path = meta.get("entry_path", "")
            direction  = meta.get("direction", "")

            # Window-expiry guard: after the 5m window closes, skip trail management
            # and let _maybe_resolve_positions handle it.
            window_slug = meta.get("window_slug", "")
            win_ts: int = 0
            win_dur: int = 300 if timeframe == "5m" else 900
            if window_slug:
                try:
                    win_ts = int(window_slug.rsplit("-", 1)[-1])
                    if now > win_ts + win_dur:
                        continue
                except (ValueError, IndexError):
                    pass
            seconds_remaining = (win_ts + win_dur - now) if win_ts else float("inf")

            market_id = pos.market_id
            peak = max(self._peak_prices.get(market_id, entry), current_price)
            self._peak_prices[market_id] = peak

            # Hold to resolution — only exit on hard stop-loss or confirmed signal reversal
            exit_reason: Optional[str] = None
            if seconds_remaining < 90 and seconds_remaining != float("inf"):
                _stop_floor = max(0.15, entry - 0.06)
            else:
                _stop_floor = max(0.15, entry - 0.10)
            if current_price <= _stop_floor:
                exit_reason = "stop_loss"

            if not exit_reason and current_price > entry + 0.10 and current_price < 0.85 and seconds_remaining > 90:
                _mdir = (
                    self._latency_arb.get_momentum_direction(asset)
                    if self._latency_arb else None
                )
                if _mdir and direction and _mdir != direction:
                    exit_reason = "signal_reversed"
                    logger.info(
                        f"Heartbeat: signal_reversed [{asset}] "
                        f"entry={entry:.3f} mid={current_price:.3f} "
                        f"direction={direction} momentum={_mdir} "
                        f"secs_left={seconds_remaining:.0f}"
                    )

            if not exit_reason and current_price < entry - 0.07 and seconds_remaining > 90:
                _mdir_down = (
                    self._latency_arb.get_momentum_direction(asset)
                    if self._latency_arb else None
                )
                if _mdir_down and direction and _mdir_down != direction:
                    exit_reason = "signal_reversed_down"
                    logger.info(
                        f"Heartbeat: signal_reversed_down [{asset}] "
                        f"entry={entry:.3f} mid={current_price:.3f} "
                        f"direction={direction} momentum={_mdir_down} "
                        f"secs_left={seconds_remaining:.0f}"
                    )

            if not exit_reason:
                continue

            if pos.token_id:
                self._being_exited.add(market_id)
                try:
                    exit_fill = await loop.run_in_executor(
                        None, self._order_manager.place_exit_sell,
                        pos.token_id, pos.size,
                    )
                finally:
                    self._being_exited.discard(market_id)
                if exit_fill is None:
                    logger.warning(
                        f"Exit SELL failed for {pos.market_id[:20]}… "
                        f"— keeping open for resolver"
                    )
                    continue
                # Use actual fill price when captured; fall back to mid if 0.0
                close_price = exit_fill if exit_fill > 0 else current_price
            else:
                close_price = current_price

            pnl = self._portfolio.close_position(market_id, close_price, exit_reason=exit_reason)
            if pnl is None:
                continue

            self._peak_prices.pop(market_id, None)
            self._risk.record_fill(pnl)
            self._risk.record_position_closed(market_id)
            logger.info(
                f"LatencyArb EXIT [{exit_reason}] {pos.question[:40]}… "
                f"entry={entry:.3f} peak={peak:.3f} "
                f"mid={current_price:.3f} fill={close_price:.3f} PnL={pnl:+.4f} USDC ({asset} {timeframe})"
            )
            await self._alerter.trade_closed(
                asset=asset, timeframe=timeframe,
                outcome="WON" if pnl > 0 else "LOST",
                pnl=pnl,
                fill_price=close_price, entry_price=entry,
                exit_reason=exit_reason,
                daily_pnl=self._risk.get_daily_pnl(),
                cumulative_pnl=self._risk.get_cumulative_pnl(),
            )

            if pnl < 0:
                self._consec_losses += 1
                self._consec_loss_total += pnl
                if self._consec_losses >= 3 and self._latency_arb is not None:
                    self._latency_arb.set_session_pause(now + 600)
                    logger.warning(
                        f"Heartbeat: session pause triggered — "
                        f"{self._consec_losses} consecutive losses"
                    )
            else:
                self._consec_losses = 0
                self._consec_loss_total = 0.0

            if self._latency_arb is not None:
                if pnl > 0:
                    self._latency_arb.on_win(timeframe, asset)
                elif exit_reason in ("stop_loss", "trail_stop", "signal_reversed", "signal_reversed_down"):
                    self._latency_arb.on_stop_loss(timeframe, asset)
                else:
                    self._latency_arb.on_loss(timeframe, asset)

    async def _maybe_resolve_positions(self) -> None:
        now = time.time()
        if now - self._last_resolve < self.RESOLVER_INTERVAL:
            return
        self._last_resolve = now

        positions = self._portfolio.all_positions()
        if not positions:
            return

        loop = asyncio.get_event_loop()
        async with aiohttp.ClientSession() as session:
            for pos in positions:
                if not pos.token_id:
                    continue

                # Skip positions where place_exit_sell is currently in flight —
                # the fill result will be used by _maybe_manage_latency_positions
                if pos.market_id in self._being_exited:
                    logger.debug(
                        f"PositionResolver: skipping {pos.market_id[:20]}… — exit sell in progress"
                    )
                    continue

                fill_price: Optional[float] = None
                _est_pnl: Optional[float] = None
                outcome: Optional[str] = None

                if fill_price is None:
                    fill_price, _est_pnl, outcome = await self._resolve_via_gamma(session, pos)

                if fill_price is None:
                    fill_price, _est_pnl, outcome = await self._resolve_via_clob_market(session, pos)
                    if fill_price is None:
                        continue

                # Use close_position's cost-based PnL as the authoritative value
                pnl = self._portfolio.close_position(pos.market_id, fill_price, exit_reason="resolved")
                if pnl is None:
                    logger.debug(
                        f"PositionResolver: {pos.market_id[:20]}… already closed — skipping"
                    )
                    continue

                logger.info(
                    f"PositionResolver: {pos.question[:40]}… -> {outcome} "
                    f"PnL={pnl:+.4f} USDC "
                    f"(size={pos.size:.4f} entry={pos.entry_price:.3f})"
                )
                self._risk.record_fill(pnl)
                self._risk.record_position_closed(pos.market_id)
                self._last_trade_ts = time.time()

                _meta = self._load_position_meta(pos.metadata_json)
                _tf = str(_meta.get("timeframe") or "?")
                _asset = str(_meta.get("asset") or "SOL")

                if pos.strategy == "latency_arb":
                    await self._alerter.trade_closed(
                        asset=_asset, timeframe=_tf,
                        outcome=outcome, pnl=pnl,
                        fill_price=fill_price, entry_price=pos.entry_price,
                        exit_reason="resolved",
                        daily_pnl=self._risk.get_daily_pnl(),
                        cumulative_pnl=self._risk.get_cumulative_pnl(),
                    )

                if pnl < 0:
                    self._consec_losses += 1
                    self._consec_loss_total += pnl
                    if self._consec_losses >= 3 and self._latency_arb is not None:
                        self._latency_arb.set_session_pause(now + 600)
                        logger.warning(
                            f"Heartbeat: session pause triggered — "
                            f"{self._consec_losses} consecutive losses"
                        )
                    if self._consec_losses >= 5:
                        await self._alerter.consecutive_losses(
                            self._consec_losses, self._consec_loss_total
                        )
                else:
                    self._consec_losses = 0
                    self._consec_loss_total = 0.0

                if self._latency_arb is not None:
                    if pnl > 0:
                        self._latency_arb.on_win(_tf, _asset)
                    else:
                        self._latency_arb.on_loss(_tf, _asset)

    async def _resolve_via_gamma(
        self, session: aiohttp.ClientSession, pos
    ) -> Tuple[Optional[float], Optional[float], Optional[str]]:
        url = "https://gamma-api.polymarket.com/markets"
        try:
            async with session.get(
                url,
                params={"clob_token_ids": pos.token_id},
                timeout=aiohttp.ClientTimeout(total=8),
            ) as resp:
                if resp.status != 200:
                    logger.warning(
                        f"PositionResolver: Gamma API returned {resp.status} for "
                        f"{pos.market_id[:20]}…"
                    )
                    return None, None, None
                data = await resp.json()
                markets = data if isinstance(data, list) else data.get("data", [])
                if not markets:
                    return None, None, None
                market = markets[0]
        except Exception as exc:
            logger.warning(f"PositionResolver: Gamma API fetch failed: {exc}")
            return None, None, None

        outcome_prices = market.get("outcomePrices")
        closed = market.get("closed", False)
        token_ids = extract_clob_token_ids(market)
        token_index = token_ids.index(pos.token_id) if pos.token_id in token_ids else None

        if outcome_prices:
            try:
                if isinstance(outcome_prices, str):
                    outcome_prices = json.loads(outcome_prices)
                prices = [float(p) for p in outcome_prices]
                if token_index is not None and token_index < len(prices):
                    token_price = prices[token_index]
                    if token_price >= 0.99:
                        return 1.0, self._position_pnl(pos, 1.0), "WON"
                    elif token_price <= 0.01:
                        return 0.0, self._position_pnl(pos, 0.0), "LOST"
            except (ValueError, IndexError):
                pass

        if closed:
            logger.warning(
                f"PositionResolver: {pos.question[:40]}… closed with no outcome "
                f"prices — marking LOST conservatively"
            )
            return 0.0, self._position_pnl(pos, 0.0), "LOST"

        return None, None, None

    async def _resolve_via_clob_market(
        self, session: aiohttp.ClientSession, pos
    ) -> Tuple[Optional[float], Optional[float], Optional[str]]:
        url = f"https://clob.polymarket.com/markets/{pos.market_id}"
        try:
            async with session.get(
                url,
                timeout=aiohttp.ClientTimeout(total=8),
            ) as resp:
                if resp.status != 200:
                    logger.debug(
                        f"PositionResolver: CLOB market endpoint returned {resp.status} "
                        f"for {pos.market_id[:20]}…"
                    )
                    return None, None, None
                market = await resp.json()
        except Exception as exc:
            logger.warning(f"PositionResolver: CLOB market fetch failed: {exc}")
            return None, None, None

        if not market.get("closed", False):
            return None, None, None

        tokens = market.get("tokens", [])
        for token in tokens:
            if str(token.get("token_id", "")) != str(pos.token_id):
                continue
            winner = token.get("winner")
            if winner is True:
                return 1.0, self._position_pnl(pos, 1.0), "WON"
            elif winner is False:
                return 0.0, self._position_pnl(pos, 0.0), "LOST"

        if tokens:
            logger.warning(
                f"PositionResolver: {pos.question[:40]}… CLOB closed, token not found "
                f"— marking LOST conservatively"
            )
            return 0.0, self._position_pnl(pos, 0.0), "LOST"

        return None, None, None

    def _position_pnl(self, pos, fill_price: float) -> float:
        if pos.side == "SELL":
            return pos.size * (pos.entry_price - fill_price)
        return pos.size * (fill_price - pos.entry_price)

    def _position_return(self, pos, mark_price: float) -> float:
        if pos.entry_price <= 0:
            return 0.0
        if pos.side == "SELL":
            return (pos.entry_price - mark_price) / pos.entry_price
        return (mark_price - pos.entry_price) / pos.entry_price

    def _load_position_meta(self, metadata_json: str) -> dict:
        if not metadata_json:
            return {}
        try:
            return json.loads(metadata_json)
        except Exception:
            return {}

    async def stop(self) -> None:
        self._running = False
