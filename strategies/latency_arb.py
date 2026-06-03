"""5-minute oracle-lag arbitrage — SOL, XRP, BTC, ETH.

Single entry path: 5M_DIRECT.

Entry requires ALL of:
  1. Binance 10s momentum >= per-asset threshold
  2. Momentum delta aligned (still accelerating) OR strong CVD
  3. Vol regime: normal or elevated only (crash/high = blocked)
  4. At least ONE signal confirmation:
       OBI  >= ENTRY_OBI_THRESHOLD  in signal direction
       CVD  >= ENTRY_CVD_THRESHOLD  in signal direction
       Volume spike ratio >= ENTRY_VOL_SPIKE_RATIO
       Chainlink lag pct >= CHAINLINK_LAG_GATE_PCT (Binance explicitly ahead of oracle)

Sizing:
  - Base $50 x price_mult (0.5-1.2x based on mid price)
  - Signal tier multiplier: CVD_STRONG/CHAINLINK_LAG = 1.5x, OBI_CONFIRM = 1.0x,
    SPIKE_ONLY = 0.8x, multiple signals confirmed = cap 1.5x
  - Hard ceiling: MAX_POSITION_SIZE_USDC
"""
from __future__ import annotations

import asyncio
import json
import math
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from config import settings
from core.ml_model import get_ml_model
from data.exchange_feed import get_exchange_feed
from data.liquidation_feed import get_liquidation_feed
from data.market_scanner import get_scanner
from data.polymarket_feed import get_polymarket_feed
from data.rtds_feed import get_rtds_feed
from monitoring.alerter import get_alerter
from strategies.base import BaseStrategy
from utils.logger import logger


class LatencyArb(BaseStrategy):
    """
    Exploits Chainlink oracle lag on Polymarket 5-minute crypto up/down markets.
    Enters when Binance has moved but the binary token hasn't repriced yet.
    All four assets (SOL, XRP, BTC, ETH) are supported.
    """

    name = "latency_arb"

    MAX_ENTRY_MID_PRICE = 0.60
    POST_EXIT_COOLDOWN_SECS = 30.0

    BASE_MOMENTUM_THRESHOLD = settings.LAB_MOMENTUM_THRESHOLD
    FLAT_MOMENTUM_MULTIPLIER = 1.0
    REJECTION_SUMMARY_INTERVAL_SECS = 60.0
    TREND_SAMPLE_INTERVAL_SECS = 10.0
    TREND_MIN_VALID_SAMPLES = 8
    MARKET_REFRESH_INTERVAL_SECS = 20.0
    SIGNAL_SAMPLE_INTERVAL_SECS = 1.0
    SIGNAL_HISTORY_RETENTION_SECS = 900.0

    def __init__(self):
        super().__init__()
        self._exchange_feed = get_exchange_feed()
        self._liq_feed = get_liquidation_feed()
        self._scanner = get_scanner()
        self._pm_feed = get_polymarket_feed()
        self._rtds_feed = get_rtds_feed()

        self.MAX_CONCURRENT = settings.LAB_MAX_CONCURRENT_POSITIONS

        self._assets: list[str] = (
            (["SOL"] if settings.SOL_LAB_ENABLED else []) +
            (["XRP"] if settings.XRP_LAB_ENABLED else []) +
            (["BTC"] if settings.BTC_LAB_ENABLED else []) +
            (["ETH"] if settings.ETH_LAB_ENABLED else [])
        )

        self._trend_slope_threshold_pct = self._normalize_trend_slope_threshold_pct(
            settings.TREND_FILTER_MIN_SLOPE
        )

        self._current_markets: dict[str, dict | None] = {a: None for a in self._assets}
        self._last_market_fetch: dict[str, float] = {a: 0.0 for a in self._assets}
        self._market_data_ts: dict[str, float] = {a: 0.0 for a in self._assets}
        self._all_markets_none_logged_at: float = 0.0

        self._last_momentum_log: dict[str, float] = {a: 0.0 for a in self._assets}

        self._price_history: dict[str, deque] = {
            a: deque(maxlen=settings.TREND_FILTER_TICKS) for a in self._assets
        }
        self._signal_history: dict[str, deque] = {a: deque() for a in self._assets}
        self._trend_direction: dict[str, str | None] = {a: None for a in self._assets}
        self._last_slope: dict[str, float] = {a: 0.0 for a in self._assets}
        self._last_warmup_log: dict[str, float] = {a: 0.0 for a in self._assets}
        self._last_warmup_sample_count: dict[str, int] = {a: -1 for a in self._assets}
        self._last_signal_sample_ts: dict[str, float] = {a: 0.0 for a in self._assets}
        self._last_trend_sample_ts: dict[str, float] = {a: 0.0 for a in self._assets}
        self._last_logged_trend: dict[str, str] = {a: "WARMUP" for a in self._assets}

        # Keyed as {asset}_5m to match heartbeat callbacks.
        self._consecutive_losses: dict[str, int] = {f"{a}_5m": 0 for a in self._assets}
        self._consecutive_wins: dict[str, int] = {f"{a}_5m": 0 for a in self._assets}
        self._consec_loss_pause_until: dict[str, float] = {}

        self._circuit_breaker_until: dict[str, float] = {a: 0.0 for a in self._assets}
        self._asset_consec_losses: dict[str, int] = {a: 0 for a in self._assets}
        self._session_pause_until: float = 0.0
        self._last_exit_ts: dict[str, float] = {a: 0.0 for a in self._assets}

        self._prev_momentum: dict[str, float] = {a: 0.0 for a in self._assets}

        self._trend_change_ts: dict[str, float] = {a: 0.0 for a in self._assets}
        self._prev_trend_direction: dict[str, str] = {a: "WARMUP" for a in self._assets}

        self._traded_this_cycle: set[str] = set()
        self._price_skip_until: dict[str, float] = {}
        self._interval_traded: dict[str, int] = {}  # populated from disk in __init__ after state_file is set

        self._rejection_log_state: dict[str, dict] = {
            a: {"signature": None, "suppressed": 0, "last_log": 0.0}
            for a in self._assets
        }

        self._startup_ts: float = time.time()
        self.STARTUP_LOCKOUT_SECS: float = float(settings.LAB_STARTUP_LOCKOUT_SECS)

        # Persist interval_traded in the storage volume so restarts don't allow
        # a second entry into a 5-minute window the bot already traded this cycle.
        self._state_file = Path(settings.DB_PATH).parent / ".lab_state.json"
        self._interval_traded = self._load_interval_traded()

        logger.info(
            "LatencyArb [5M-ONLY] config: "
            f"assets={self._assets} "
            f"max_concurrent={self.MAX_CONCURRENT} "
            f"base_threshold={self.BASE_MOMENTUM_THRESHOLD:.4%} "
            f"obi_gate={settings.ENTRY_OBI_THRESHOLD:.2f} "
            f"cvd_gate={settings.ENTRY_CVD_THRESHOLD:.2f} "
            f"chainlink_lag_gate={settings.CHAINLINK_LAG_GATE_PCT:.4%} "
            f"vol_spike_gate={settings.ENTRY_VOL_SPIKE_RATIO:.1f}x"
        )

    async def run(self) -> None:
        logger.info("LatencyArb starting")
        while self._running:
            if self._check_halted():
                await asyncio.sleep(5)
                continue
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(f"LatencyArb tick error: {exc}")
            await asyncio.sleep(settings.LAB_POLL_INTERVAL)

    async def _tick(self) -> None:
        self._traded_this_cycle = set()
        await self._refresh_all_markets()
        total_open = self._latency_open_count()
        now = time.time()
        for asset in self._assets:
            await self._tick_asset(asset, total_open, now)

    async def _tick_asset(self, asset: str, total_open: int, now: float) -> None:
        symbol = f"{asset}/USDT"
        raw_price = self._exchange_feed.get_price(symbol)
        price = raw_price or 0.0
        self._sample_asset_price(asset, raw_price, now)

        elapsed_since_start = now - self._startup_ts
        if elapsed_since_start < self.STARTUP_LOCKOUT_SECS:
            remaining = self.STARTUP_LOCKOUT_SECS - elapsed_since_start
            if now - self._last_momentum_log.get(asset, 0) >= 60:
                self._last_momentum_log[asset] = now
                logger.info(
                    f"LatencyArb: post-restart lockout [{asset}] — "
                    f"{remaining:.0f}s remaining"
                )
            return

        if now < self._session_pause_until:
            _rem = int(self._session_pause_until - now)
            if now - self._last_momentum_log.get(asset, 0) >= 60:
                self._last_momentum_log[asset] = now
                logger.info(f"LatencyArb: session pause [{asset}] — {_rem}s remaining")
            return

        momentum = self._exchange_feed.get_momentum(symbol)
        momentum_delta = momentum - self._prev_momentum.get(asset, momentum)
        self._prev_momentum[asset] = momentum

        if now - self._last_trend_sample_ts[asset] >= self.TREND_SAMPLE_INTERVAL_SECS:
            self._update_trend(asset, price)
            self._last_trend_sample_ts[asset] = now

        if now - self._last_momentum_log[asset] >= 15:
            ob = self._exchange_feed.get_order_book_imbalance(symbol)
            ob_str = f"{ob:+.3f}" if ob is not None else "None"
            req = self._momentum_threshold(asset)
            logger.debug(
                f"LatencyArb tick: {asset}={price:.4f} "
                f"momentum={momentum:+.4%} threshold={req:.3%} "
                f"OB={ob_str} trend={self._trend_state_label(asset)}"
            )
            self._last_momentum_log[asset] = now

        if self._trend_state_label(asset) == "WARMUP":
            self._log_trend_warmup(asset)
            return

        if total_open >= self.MAX_CONCURRENT:
            self._log_rejection(asset, "capacity_full", momentum=momentum)
            return

        required = self._momentum_threshold(asset)
        if abs(momentum) < required:
            self._log_rejection(asset, "weak_momentum", momentum=momentum, threshold=required)
            return

        market = self._get_market_if_fresh(asset)
        if market is None:
            return

        slug = market["slug"]
        if slug in self._traded_this_cycle:
            return
        if now < self._price_skip_until.get(slug, 0):
            return

        traded = await self._trade_updown(market, asset, momentum, momentum_delta)
        if traded:
            self._traded_this_cycle.add(slug)
        else:
            self._price_skip_until[slug] = now + 15.0

    async def _refresh_all_markets(self) -> None:
        now = time.time()
        for asset in self._assets:
            if now - self._last_market_fetch[asset] > self.MARKET_REFRESH_INTERVAL_SECS:
                market = await self._scanner.get_updown_market_for(asset, 5)
                self._last_market_fetch[asset] = now
                if market is not None:
                    self._current_markets[asset] = market
                    self._market_data_ts[asset] = now
                    self._pm_feed.subscribe([
                        market["up_token_id"],
                        market["down_token_id"],
                    ])

        if all(v is None for v in self._current_markets.values()):
            if now - self._all_markets_none_logged_at > 300:
                self._all_markets_none_logged_at = now
                logger.warning(
                    "LatencyArb: ALL 5m markets None — Gamma API circuit breaker may be open"
                )

    def _get_market_if_fresh(self, asset: str) -> dict | None:
        market = self._current_markets.get(asset)
        if market is None:
            return None
        age = time.time() - self._market_data_ts.get(asset, 0.0)
        if age > 600:
            return None
        return market

    async def _trade_updown(
        self,
        updown: dict,
        asset: str,
        momentum: float,
        momentum_delta: float | None = None,
    ) -> bool:
        """Enter a 5m updown market. Returns True if order was placed."""
        symbol = f"{asset}/USDT"
        market = updown["market"]
        market_id = market.get("conditionId") or market.get("id", "")
        question = market.get("question", updown["slug"])
        slug = updown["slug"]

        if not market.get("acceptingOrders", True):
            return False
        if self._portfolio.has_position(market_id):
            return False

        if time.time() < self._circuit_breaker_until.get(asset, 0.0):
            _rem = int(self._circuit_breaker_until[asset] - time.time())
            logger.info(
                f"LatencyArb reject [{asset}]: reason=circuit_breaker {_rem}s remaining"
            )
            return False

        _exit_age = time.time() - self._last_exit_ts.get(asset, 0.0)
        if _exit_age < self.POST_EXIT_COOLDOWN_SECS:
            logger.debug(
                f"LatencyArb reject [{asset}]: reason=post_exit_cooldown "
                f"{self.POST_EXIT_COOLDOWN_SECS - _exit_age:.0f}s remaining"
            )
            return False

        _vol_regime = self._exchange_feed.get_vol_regime(symbol)
        _cascade = self._liq_feed.is_cascade_active(asset)
        _vol_ratio = self._exchange_feed.get_vol_ratio(symbol)
        if _cascade or _vol_regime in ("high", "crash"):
            logger.info(
                f"LatencyArb reject [{asset}]: reason=regime_gate "
                f"regime={_vol_regime} cascade={_cascade} vol_ratio={_vol_ratio:.2f}x"
            )
            return False

        required = self._momentum_threshold(asset)
        direction = self._direction_from_momentum(momentum, required)
        if direction is None:
            return False

        window_secs = 300
        ts = (int(time.time()) // window_secs) * window_secs
        seconds_remaining = ts + window_secs - time.time()
        if seconds_remaining < 120:
            logger.debug(
                f"LatencyArb: skipping {slug} — only {seconds_remaining:.0f}s remaining"
            )
            return False

        if self._interval_traded.get(asset) == ts:
            logger.info(
                f"LatencyArb reject [{asset}]: reason=interval_already_traded "
                f"window={ts} — already entered this asset in this 5m interval"
            )
            return False

        token_id = updown["up_token_id"] if direction == "UP" else updown["down_token_id"]
        if any(p.token_id == token_id for p in self._portfolio.all_positions()):
            logger.debug(f"LatencyArb: SKIPPED {slug} — already holding token")
            return False

        _ws_ask = self._pm_feed.get_best_ask(token_id)
        _mid_from_ws = _ws_ask is not None and 0 < _ws_ask < 1
        mid = _ws_ask
        if not _mid_from_ws:
            try:
                mid = await asyncio.get_running_loop().run_in_executor(
                    None, self._client.get_midpoint, token_id
                )
            except Exception:
                return False
        else:
            logger.debug(f"PM feed: using live ask={mid:.4f} for {token_id[:16]}…")

        # Hard sanity guard — catches WS feed glitches returning near-zero prices.
        # This must stay before any other mid-dependent logic.
        _min_mid, _max_mid = self._mid_price_window(asset)
        if not isinstance(mid, (int, float)) or mid < _min_mid or mid > _max_mid:
            logger.error(
                f"LatencyArb HARD REJECT [{asset}]: mid={mid!r} outside "
                f"[{_min_mid:.2f}, {_max_mid:.2f}] — possible WS feed glitch"
            )
            return False

        if mid <= 0 or mid >= 1 or mid < 0.20 or mid > self.MAX_ENTRY_MID_PRICE:
            return False

        _min, _max = self._mid_price_window(asset)
        if mid < _min or mid > _max:
            logger.info(
                f"LatencyArb reject [{asset}]: reason=price_window "
                f"mid={mid:.3f} outside [{_min:.3f}, {_max:.3f}]"
            )
            return False

        if settings.TREND_FILTER_ENABLED and self._trend_direction[asset] is not None:
            if direction != self._trend_direction[asset]:
                logger.info(
                    f"LatencyArb reject [{asset}]: reason=trend_blocked "
                    f"signal={direction} trend={self._trend_direction[asset]} "
                    f"slope={self._last_slope[asset]:+.5f}"
                )
                return False

        if asset == "SOL" and self._last_slope[asset] > 0.25:
            logger.info(
                f"LatencyArb reject [SOL]: reason=sol_slope_too_high "
                f"slope={self._last_slope[asset]:.4f} (>0.25 — strong Binance uptrend, loss pattern)"
            )
            return False

        _consec_key = f"{asset}_5m"
        _gate_until = self._consec_loss_pause_until.get(_consec_key, 0.0)
        if time.time() < _gate_until:
            logger.info(
                f"LatencyArb: CONSEC-LOSS GATE [{_consec_key}] — "
                f"{_gate_until - time.time():.0f}s remaining"
            )
            return False

        imbalance = self._exchange_feed.get_order_book_imbalance(symbol)
        _cvd = (
            self._exchange_feed.get_cvd(symbol, settings.LAB_CVD_WINDOW_SECS)
            if settings.LAB_CVD_ENABLED else None
        )
        _vol_spike = self._exchange_feed.get_volume_spike_ratio(symbol)
        _binance_price = self._exchange_feed.get_price(symbol) or 0.0
        _cl_lag_pct = self._rtds_feed.get_chainlink_lag_pct(asset.lower(), _binance_price)

        _obi_ok = (
            imbalance is not None
            and abs(imbalance) >= settings.ENTRY_OBI_THRESHOLD
            and (
                (direction == "UP" and imbalance > 0)
                or (direction == "DOWN" and imbalance < 0)
            )
        )
        _cvd_ok = (
            _cvd is not None
            and abs(_cvd) >= settings.ENTRY_CVD_THRESHOLD
            and (
                (direction == "UP" and _cvd > 0)
                or (direction == "DOWN" and _cvd < 0)
            )
        )
        _spike_ok = _vol_spike >= settings.ENTRY_VOL_SPIKE_RATIO
        _cl_ok = (
            _cl_lag_pct is not None
            and (
                (direction == "UP" and _cl_lag_pct >= settings.CHAINLINK_LAG_GATE_PCT)
                or (direction == "DOWN" and _cl_lag_pct <= -settings.CHAINLINK_LAG_GATE_PCT)
            )
        )

        if not (_obi_ok or _cvd_ok or _spike_ok or _cl_ok):
            _abs_imb = abs(imbalance) if imbalance is not None else None
            logger.info(
                f"LatencyArb reject [{asset}]: reason=no_signal_confirmation "
                f"direction={direction} "
                f"obi={'YES' if _obi_ok else f'{_abs_imb:.2f}' if _abs_imb is not None else 'n/a'} "
                f"cvd={'YES' if _cvd_ok else f'{_cvd:.3f}' if _cvd is not None else 'n/a'} "
                f"spike={'YES' if _spike_ok else f'{_vol_spike:.2f}x'} "
                f"cl_lag={'YES' if _cl_ok else f'{_cl_lag_pct:.4f}' if _cl_lag_pct is not None else 'n/a'}"
            )
            return False

        # SOL UP: require positive CVD — SOL pumps without taker buy flow mean-revert
        if asset == "SOL" and direction == "UP" and _cvd is not None and _cvd <= 0:
            logger.info(f"LatencyArb reject [SOL]: reason=sol_up_no_cvd cvd={_cvd:.3f}")
            return False

        if momentum_delta is not None:
            _delta_aligned = (
                (momentum > 0 and momentum_delta > 0)
                or (momentum < 0 and momentum_delta < 0)
            )
            _cvd_confirms = (
                _cvd is not None and (
                    (momentum > 0 and _cvd >= settings.LAB_CVD_STRONG_THRESHOLD)
                    or (momentum < 0 and _cvd <= -settings.LAB_CVD_STRONG_THRESHOLD)
                )
            )
            if (momentum_delta == 0 or not _delta_aligned) and not _cvd_confirms:
                logger.info(
                    f"LatencyArb reject [{asset}]: reason=delta_not_aligned "
                    f"momentum={momentum:+.4%} delta={momentum_delta:+.4%} "
                    f"cvd={f'{_cvd:.3f}' if _cvd is not None else 'n/a'}"
                )
                return False

        _peer = {"SOL": "XRP", "XRP": "SOL", "BTC": "ETH", "ETH": "BTC"}.get(asset, "BTC")
        _peer_mom = self._exchange_feed.get_momentum(f"{_peer}/USDT") or 0.0
        _peer_same = self._direction_from_momentum(_peer_mom, self.BASE_MOMENTUM_THRESHOLD) == direction
        _cross_asset_agree = 0
        if _peer_same:
            _validator = "BTC" if asset in ("SOL", "XRP") else "SOL"
            _val_mom = self._exchange_feed.get_momentum(f"{_validator}/USDT") or 0.0
            _cross_asset_agree = int(
                self._direction_from_momentum(_val_mom, self.BASE_MOMENTUM_THRESHOLD) == direction
            )
            if _cross_asset_agree == 0 and settings.LAB_CROSS_ASSET_VALIDATOR:
                logger.info(
                    f"LatencyArb reject [{asset}]: reason=ca_not_aligned "
                    f"peer={_peer} same_dir=True validator={_validator} "
                    f"val_momentum={_val_mom:+.4%}"
                )
                return False

        _now_ts_range = time.time()
        _prices_15m = [
            p for _ts, p in self._signal_history[asset]
            if _now_ts_range - _ts <= 900.0 and p > 0
        ]
        _asset_range_15m = (
            (max(_prices_15m) - min(_prices_15m)) / (sum(_prices_15m) / len(_prices_15m))
            if len(_prices_15m) >= 2 else 0.0
        )

        if asset == "ETH" and _asset_range_15m >= 0.004:
            logger.info(
                f"LatencyArb reject [ETH]: reason=eth_range15m_high "
                f"range15m={_asset_range_15m:.4f} (>=0.004 — volatile ETH, 0 wins in history)"
            )
            return False

        _trade_age = self._pm_feed.get_last_trade_age(token_id)
        _freshness = (
            "FRESH" if (_trade_age is None or _trade_age > 30)
            else "ACTIVE" if _trade_age > 10
            else "HOT"
        )

        # Filter: token price too low — below 42¢ means market strongly disagrees,
        # sellers of that token are absent (nobody provides liquidity on the losing side)
        if mid < 0.42:
            logger.info(
                f"LatencyArb reject [{asset}]: reason=mid_too_low mid={mid:.3f} "
                f"(below 0.42 threshold — thin orderbook)"
            )
            return False

        logger.info(
            f"LatencyArb signals [{asset}]: "
            f"binance={_binance_price:.4f} "
            f"cl_lag={f'{_cl_lag_pct:.4f}%' if _cl_lag_pct is not None else 'n/a'} "
            f"pm_freshness={_freshness} "
            f"obi={f'{imbalance:+.3f}' if imbalance is not None else 'n/a'} "
            f"cvd={f'{_cvd:+.3f}' if _cvd is not None else 'n/a'} "
            f"vol_spike={_vol_spike:.2f}x"
        )

        base_size = settings.LAB_BASE_SIZE_USDC
        size_usdc = base_size

        _signal_count = sum([_obi_ok, _cvd_ok, _spike_ok, _cl_ok])
        if _cl_ok:
            ob_tier, ob_mult = "CHAINLINK_LAG", 1.5
        elif _cvd_ok and _signal_count >= 2:
            ob_tier, ob_mult = "CVD_MULTI", 1.5
        elif _cvd_ok:
            ob_tier, ob_mult = "CVD_STRONG", settings.LAB_OB_SIZE_STRONG
        elif _obi_ok and _spike_ok:
            ob_tier, ob_mult = "OBI_SPIKE", 1.3
        elif _obi_ok:
            ob_tier, ob_mult = "OBI_CONFIRM", 1.0
        else:
            ob_tier, ob_mult = "SPIKE_ONLY", 0.8

        if (imbalance is None or abs(imbalance) < 0.10) and ob_mult > 1.0:
            ob_mult = 1.0
            ob_tier += "_OBI_CAPPED"

        size_usdc = min(size_usdc * ob_mult, settings.MAX_POSITION_SIZE_USDC)

        logger.info(
            f"LatencyArb size [{asset}]: base=${base_size:.0f} "
            f"{ob_tier}x{ob_mult:.2f} "
            f"-> ${size_usdc:.2f} (mid={mid:.3f} dir={direction})"
        )

        _now = datetime.now()
        _trend_label = self._last_logged_trend.get(asset)
        _consec_losses = self._consecutive_losses.get(_consec_key, 0)
        _consec_wins = self._consecutive_wins.get(_consec_key, 0)

        if asset == "ETH" and _consec_losses > 0:
            logger.info(
                f"LatencyArb reject [ETH]: reason=eth_consec_loss_gate "
                f"consec={_consec_losses} (ETH 0 wins after prior loss in history)"
            )
            return False

        _secs_since_trend = time.time() - self._trend_change_ts.get(asset, 0)
        _prev_trend = self._prev_trend_direction.get(asset)
        _ml_prob = get_ml_model().predict(
            entry_price=mid,
            momentum=momentum,
            ob_imbalance=imbalance,
            trend_slope=self._last_slope.get(asset),
            trend_direction=_trend_label,
            consec_losses=_consec_losses,
            asset=asset,
            timeframe="5m",
            hour=_now.hour,
            dow=_now.weekday(),
            momentum_delta=momentum_delta,
            secs_since_trend_change=_secs_since_trend,
            prev_trend_direction=_prev_trend,
            entry_path="5M_DIRECT",
            consec_wins=_consec_wins,
            ob_at_queue_time=None,
            cross_asset_agree=_cross_asset_agree,
            asset_range_15m=_asset_range_15m,
            cvd_at_entry=_cvd,
            window_slug=slug,
        )
        if _ml_prob is not None:
            logger.info(
                f"MLShadow [{asset}/5m]: p_win={_ml_prob:.3f} "
                f"mid={mid:.3f} mom={momentum:+.4%} "
                f"cvd={f'{_cvd:+.3f}' if _cvd is not None else 'N/A'}"
            )

        self._execute_signal(
            market_id, token_id, question,
            "BUY", mid, size_usdc, momentum,
            f"{symbol} ({direction}) [{slug}]",
            asset=asset,
            ob_imbalance=imbalance,
            cvd_at_entry=_cvd,
            trend_slope=self._last_slope.get(asset),
            trend_direction=_trend_label,
            consec_losses=_consec_losses,
            ml_win_prob=_ml_prob,
            momentum_delta=momentum_delta,
            secs_since_trend_change=_secs_since_trend,
            prev_trend_direction=_prev_trend,
            consec_wins=_consec_wins,
            cross_asset_agree=_cross_asset_agree,
            asset_range_15m=_asset_range_15m,
            window_slug=slug,
        )
        self._interval_traded[asset] = ts
        self._persist_interval_traded()
        return True

    def _update_trend(self, asset: str, price: float) -> None:
        if not self._is_valid_price(price):
            self._trend_direction[asset] = None
            self._last_slope[asset] = 0.0
            return

        self._price_history[asset].append(price)
        required_samples = self._required_trend_samples()
        if len(self._price_history[asset]) < required_samples:
            self._trend_direction[asset] = None
            self._last_slope[asset] = 0.0
            return

        prices = list(self._price_history[asset])
        n = len(prices)
        x_mean = (n - 1) / 2
        y_mean = sum(prices) / n
        numerator = sum((i - x_mean) * (prices[i] - y_mean) for i in range(n))
        denominator = sum((i - x_mean) ** 2 for i in range(n))
        slope = numerator / denominator if denominator else 0.0
        slope_pct = (slope * n) / y_mean * 100 if y_mean else 0.0
        self._last_slope[asset] = slope_pct

        _threshold = self._trend_slope_threshold_for_asset(asset)
        if slope_pct > _threshold:
            new_trend = "UP"
        elif slope_pct < -_threshold:
            new_trend = "DOWN"
        else:
            new_trend = "FLAT"

        self._trend_direction[asset] = None if new_trend == "FLAT" else new_trend

        if new_trend != self._last_logged_trend[asset]:
            logger.info(
                f"Trend [{asset}]: {self._last_logged_trend[asset]} -> {new_trend} "
                f"(slope={slope_pct:.4f}% range={max(prices)-min(prices):.4f} n={n})"
            )
            self._prev_trend_direction[asset] = self._last_logged_trend[asset]
            self._trend_change_ts[asset] = time.time()
            self._last_logged_trend[asset] = new_trend

    def on_stop_loss(self, timeframe: str | None = None, asset: str = "SOL") -> None:
        key = f"{asset}_5m"
        self._consecutive_losses[key] = self._consecutive_losses.get(key, 0) + 1
        self._consecutive_wins[key] = 0
        self._last_exit_ts[asset] = time.time()
        losses = self._consecutive_losses[key]
        logger.warning(f"LatencyArb: stop-loss on {key} (consecutive={losses})")

        _now = time.time()
        _cb_end = max(self._circuit_breaker_until.get(asset, 0.0), _now + 305)
        self._circuit_breaker_until[asset] = _cb_end
        logger.info(f"LatencyArb: per-asset cooldown [{asset}] — 305s after stop-loss")

        if losses >= settings.LAB_CONSEC_LOSS_PAUSE:
            self._consec_loss_pause_until[key] = (
                time.time() + settings.LAB_CONSEC_LOSS_PAUSE_SECS
            )
            logger.warning(
                f"LatencyArb: CONSEC-LOSS GATE ON [{key}] — "
                f"{settings.LAB_CONSEC_LOSS_PAUSE_SECS}s pause after {losses} losses"
            )

        _now = time.time()
        self._asset_consec_losses[asset] = self._asset_consec_losses.get(asset, 0) + 1
        _cb_losses = settings.LAB_CIRCUIT_BREAKER_LOSSES
        _cb_pause  = settings.LAB_CIRCUIT_BREAKER_PAUSE_SECS
        if self._asset_consec_losses[asset] >= _cb_losses and _now >= self._circuit_breaker_until.get(asset, 0.0):
            self._circuit_breaker_until[asset] = _now + _cb_pause
            _pause_min = _cb_pause // 60
            logger.warning(
                f"LatencyArb: CIRCUIT BREAKER [{asset}] — {_cb_losses} consec losses, paused {_pause_min}min"
            )
            asyncio.ensure_future(get_alerter().send(
                f"[{asset}] circuit breaker: {_cb_losses} consecutive losses — paused {_pause_min}min",
                category=f"circuit_breaker_{asset.lower()}",
                cooldown=3600,
            ))

    def on_win(self, timeframe: str | None = None, asset: str = "SOL") -> None:
        key = f"{asset}_5m"
        self._consecutive_losses[key] = 0
        self._consecutive_wins[key] = self._consecutive_wins.get(key, 0) + 1
        self._asset_consec_losses[asset] = 0
        self._last_exit_ts[asset] = time.time()
        if time.time() < self._consec_loss_pause_until.get(key, 0):
            self._consec_loss_pause_until[key] = 0.0
            logger.info(f"LatencyArb: CONSEC-LOSS GATE CLEARED [{key}] — win")
        if self._session_pause_until > 0.0:
            self._session_pause_until = 0.0
            logger.info("LatencyArb: session pause cleared — win")
        logger.info(f"LatencyArb: win [{key}] consec_wins={self._consecutive_wins[key]}")

    def set_session_pause(self, until: float) -> None:
        if until > self._session_pause_until:
            self._session_pause_until = until
            _mins = int((until - time.time()) // 60)
            logger.warning(f"LatencyArb: SESSION PAUSE set — {_mins}min (all assets blocked)")

    def get_momentum_direction(self, asset: str) -> str | None:
        symbol = f"{asset}/USDT"
        momentum = self._exchange_feed.get_momentum(symbol)
        if momentum is None:
            return None
        required = self._momentum_threshold(asset)
        return self._direction_from_momentum(momentum, required)

    def on_loss(self, timeframe: str | None = None, asset: str = "SOL") -> None:
        key = f"{asset}_5m"
        self._consecutive_losses[key] = self._consecutive_losses.get(key, 0) + 1
        self._consecutive_wins[key] = 0
        self._last_exit_ts[asset] = time.time()
        losses = self._consecutive_losses[key]
        logger.info(f"LatencyArb: loss [{key}] consecutive={losses}")
        if losses >= settings.LAB_CONSEC_LOSS_PAUSE:
            self._consec_loss_pause_until[key] = (
                time.time() + settings.LAB_CONSEC_LOSS_PAUSE_SECS
            )
        _now = time.time()
        self._asset_consec_losses[asset] = self._asset_consec_losses.get(asset, 0) + 1
        _cb_losses = settings.LAB_CIRCUIT_BREAKER_LOSSES
        _cb_pause  = settings.LAB_CIRCUIT_BREAKER_PAUSE_SECS
        if self._asset_consec_losses[asset] >= _cb_losses and _now >= self._circuit_breaker_until.get(asset, 0.0):
            self._circuit_breaker_until[asset] = _now + _cb_pause
            _pause_min = _cb_pause // 60
            logger.warning(
                f"LatencyArb: CIRCUIT BREAKER [{asset}] — {_cb_losses} consec losses, paused {_pause_min}min"
            )

    def _execute_signal(
        self,
        market_id: str,
        token_id: str,
        question: str,
        side: str,
        price: float,
        size_usdc: float,
        momentum: float,
        symbol: str,
        asset: str = "SOL",
        ob_imbalance: float | None = None,
        cvd_at_entry: float | None = None,
        trend_slope: float | None = None,
        trend_direction: str | None = None,
        consec_losses: int | None = None,
        ml_win_prob: float | None = None,
        momentum_delta: float | None = None,
        secs_since_trend_change: float | None = None,
        prev_trend_direction: str | None = None,
        consec_wins: int | None = None,
        cross_asset_agree: int | None = None,
        asset_range_15m: float | None = None,
        window_slug: str = "",
        entry_path: str = "5M_DIRECT",
    ) -> None:
        _direction = "UP" if momentum > 0 else "DOWN"
        try:
            result = self._orders.place_market_order(
                strategy=self.name,
                market_id=market_id,
                token_id=token_id,
                question=question,
                side=side,
                size_usdc=size_usdc,
                price=price,
                asset=asset,
                momentum_at_entry=momentum,
                ob_imbalance_at_entry=ob_imbalance,
                cvd_at_entry=cvd_at_entry,
                trend_slope_at_entry=trend_slope,
                trend_direction_at_entry=trend_direction,
                consec_losses_at_entry=consec_losses,
                timeframe="5m",
                ml_win_prob=ml_win_prob,
                momentum_delta=momentum_delta,
                secs_since_trend_change=secs_since_trend_change,
                prev_trend_direction=prev_trend_direction,
                entry_path=entry_path,
                consec_wins=consec_wins,
                ob_at_queue_time=None,
                cross_asset_agree=cross_asset_agree,
                asset_range_15m=asset_range_15m,
                direction=_direction,
            )
            if result:
                _actual_shares = result.get("_actual_shares") or 0.0
                _fill_price = result.get("_fill_price") or price
                _usdc_cost = result.get("_usdc_cost") or size_usdc
                if _actual_shares <= 0:
                    _actual_shares = (size_usdc / price) if price > 0 else 0
                    _fill_price = price
                self._portfolio.add_position(
                    market_id=market_id,
                    token_id=token_id,
                    question=question,
                    strategy=self.name,
                    side=side,
                    size=_actual_shares,
                    entry_price=_fill_price,
                    usdc_cost=_usdc_cost,
                    metadata_json=json.dumps({
                        "timeframe": "5m",
                        "window_slug": window_slug,
                        "asset": asset,
                        "direction": "UP" if momentum > 0 else "DOWN",
                        "entry_path": entry_path,
                    }),
                )
                logger.info(
                    f"LatencyArb: {side} ${size_usdc:.2f} @ {price:.3f} "
                    f"(eff={_fill_price:.4f}) on {question[:40]}... "
                    f"momentum={momentum:+.4%}"
                )
                asyncio.ensure_future(get_alerter().trade_opened(
                    asset=asset,
                    direction="UP" if momentum > 0 else "DOWN",
                    timeframe="5m",
                    entry_path="5M_DIRECT",
                    size_usdc=size_usdc,
                    mid=price,
                    momentum=momentum,
                    ml_prob=ml_win_prob,
                    dry_run=settings.DRY_RUN,
                ))
            else:
                if window_slug:
                    self._price_skip_until[window_slug] = time.time() + 15.0
        except AssertionError as exc:
            logger.warning(f"LatencyArb order rejected: {exc}")
            if window_slug:
                self._price_skip_until[window_slug] = time.time() + 15.0

    def _latency_open_count(self) -> int:
        return sum(1 for p in self._portfolio.all_positions() if p.strategy == self.name)

    def _momentum_threshold(self, asset: str) -> float:
        base = self.BASE_MOMENTUM_THRESHOLD
        if self._trend_direction[asset] is None:
            base *= self.FLAT_MOMENTUM_MULTIPLIER
        mult = {
            "SOL": settings.SOL_5M_MOMENTUM_MULT,
            "XRP": settings.XRP_5M_MOMENTUM_MULT,
            "BTC": settings.BTC_5M_MOMENTUM_MULT,
            "ETH": settings.ETH_5M_MOMENTUM_MULT,
        }.get(asset, 1.0)
        return base * mult

    def _mid_price_window(self, asset: str) -> tuple[float, float]:
        return {
            "SOL": (settings.SOL_5M_MID_PRICE_MIN, settings.SOL_5M_MID_PRICE_MAX),
            "XRP": (settings.XRP_5M_MID_PRICE_MIN, settings.XRP_5M_MID_PRICE_MAX),
            "BTC": (settings.BTC_5M_MID_PRICE_MIN, settings.BTC_5M_MID_PRICE_MAX),
            "ETH": (settings.ETH_5M_MID_PRICE_MIN, settings.ETH_5M_MID_PRICE_MAX),
        }.get(asset, (settings.LAB_5M_MID_PRICE_MIN, settings.LAB_5M_MID_PRICE_MAX))

    def _trend_slope_threshold_for_asset(self, asset: str) -> float:
        raw = {
            "SOL": settings.SOL_TREND_FILTER_MIN_SLOPE,
            "XRP": settings.XRP_TREND_FILTER_MIN_SLOPE,
            "BTC": settings.BTC_TREND_FILTER_MIN_SLOPE,
            "ETH": settings.ETH_TREND_FILTER_MIN_SLOPE,
        }.get(asset, settings.TREND_FILTER_MIN_SLOPE)
        return self._normalize_trend_slope_threshold_pct(raw)

    def _normalize_trend_slope_threshold_pct(self, raw_value: float) -> float:
        raw = abs(float(raw_value))
        return raw * 100 if raw <= 0.05 else raw

    def _direction_from_momentum(self, momentum: float, threshold: float) -> str | None:
        if momentum >= threshold:
            return "UP"
        if momentum <= -threshold:
            return "DOWN"
        return None

    def _trend_state_label(self, asset: str) -> str:
        if len(self._price_history[asset]) < self._required_trend_samples():
            return "WARMUP"
        return self._trend_direction[asset] or "FLAT"

    def _required_trend_samples(self) -> int:
        return max(2, min(settings.TREND_FILTER_TICKS, self.TREND_MIN_VALID_SAMPLES))

    def _is_valid_price(self, price: float | None) -> bool:
        if price is None:
            return False
        try:
            v = float(price)
        except (TypeError, ValueError):
            return False
        return math.isfinite(v) and v > 0

    def _sample_asset_price(self, asset: str, price: float | None, now: float) -> None:
        if not self._is_valid_price(price):
            return
        if now - self._last_signal_sample_ts[asset] < self.SIGNAL_SAMPLE_INTERVAL_SECS:
            return
        self._last_signal_sample_ts[asset] = now
        self._signal_history[asset].append((now, float(price)))
        cutoff = now - self.SIGNAL_HISTORY_RETENTION_SECS
        history = self._signal_history[asset]
        while history and history[0][0] < cutoff:
            history.popleft()

    def _log_trend_warmup(self, asset: str) -> None:
        now = time.time()
        count = len(self._price_history[asset])
        if (
            count == self._last_warmup_sample_count[asset]
            and now - self._last_warmup_log[asset] < 60
        ):
            return
        self._last_warmup_log[asset] = now
        self._last_warmup_sample_count[asset] = count
        logger.info(
            f"LatencyArb: trend warmup [{asset}] "
            f"({count}/{self._required_trend_samples()} samples)"
        )

    def _load_interval_traded(self) -> dict[str, int]:
        now = time.time()
        current_window = (int(now) // 300) * 300
        try:
            data = json.loads(self._state_file.read_text())
            return {
                k: v for k, v in data.get("interval_traded", {}).items()
                if isinstance(v, (int, float)) and int(v) >= current_window
            }
        except Exception:
            return {}

    def _persist_interval_traded(self) -> None:
        try:
            self._state_file.write_text(json.dumps({"interval_traded": self._interval_traded}))
        except Exception as exc:
            logger.debug(f"LatencyArb: could not persist interval_traded: {exc}")

    def _log_rejection(
        self,
        asset: str,
        reason: str,
        momentum: float | None = None,
        threshold: float | None = None,
        extra: str = "",
    ) -> None:
        now = time.time()
        mom_str = f"{momentum:+.4%}" if momentum is not None else "n/a"
        thr_str = f"{threshold:.4%}" if threshold is not None else "n/a"
        sig = (reason, self._trend_state_label(asset), mom_str)
        state = self._rejection_log_state.get(asset, {"signature": None, "suppressed": 0, "last_log": 0.0})
        _noisy = {"weak_momentum", "capacity_full"}
        _log = logger.debug if reason in _noisy else logger.info
        if state["signature"] != sig:
            state.update({"signature": sig, "suppressed": 0, "last_log": now})
            self._rejection_log_state[asset] = state
            _log(
                f"LatencyArb reject [{asset}]: reason={reason} "
                f"momentum={mom_str} threshold={thr_str} "
                f"trend={self._trend_state_label(asset)}{extra}"
            )
            return
        state["suppressed"] = int(state["suppressed"]) + 1
        if now - float(state["last_log"]) >= self.REJECTION_SUMMARY_INTERVAL_SECS:
            suppressed = int(state["suppressed"])
            state.update({"suppressed": 0, "last_log": now})
            _log(
                f"LatencyArb reject [{asset}]: reason={reason} x{suppressed} "
                f"trend={self._trend_state_label(asset)}{extra}"
            )
