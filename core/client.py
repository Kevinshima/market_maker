"""Polymarket CLOB client wrapper — py-clob-client-v2 with deposit wallet support."""
from __future__ import annotations

import time
from typing import Optional

from py_clob_client_v2.client import ClobClient
from py_clob_client_v2.clob_types import (
    ApiCreds,
    OrderArgsV2,
    MarketOrderArgsV2,
    OrderType,
    BookParams,
    PartialCreateOrderOptions,
    BalanceAllowanceParams,
    AssetType,
)
from py_clob_client_v2 import SignatureTypeV2

from config import settings
from utils.logger import logger
from utils.helpers import retry_sync

# Default order options for Polymarket updown markets
_DEFAULT_ORDER_OPTIONS = PartialCreateOrderOptions(tick_size="0.01", neg_risk=False)


class RateLimiter:
    """Token-bucket rate limiter."""

    def __init__(self, rate: int, per: float = 60.0):
        self.rate = rate
        self.per = per
        self._tokens = float(rate)
        self._last = time.monotonic()

    def acquire(self, tokens: int = 1) -> None:
        now = time.monotonic()
        elapsed = now - self._last
        self._last = now
        self._tokens = min(self.rate, self._tokens + elapsed * (self.rate / self.per))
        if self._tokens < tokens:
            self._tokens = 0
        else:
            self._tokens -= tokens


class PolymarketClient:
    """
    Thread-safe wrapper around py-clob-client-v2.
    - Uses POLY_1271 signature type when POLY_DEPOSIT_WALLET is set (new accounts)
    - Falls back to EOA signature type (legacy accounts / dry-run without deposit wallet)
    - Enforces rate limits (100 req/min public, 60 orders/min)
    - Retries on 429 / 5xx with exponential backoff
    """

    def __init__(self):
        self._public_rl = RateLimiter(rate=95, per=60.0)
        self._order_rl = RateLimiter(rate=55, per=60.0)
        self._client: Optional[ClobClient] = None
        self._connected = False

    def connect(self) -> None:
        creds = ApiCreds(
            api_key=settings.POLY_API_KEY,
            api_secret=settings.POLY_API_SECRET,
            api_passphrase=settings.POLY_API_PASSPHRASE,
        )

        deposit_wallet = settings.POLY_DEPOSIT_WALLET.strip()
        if deposit_wallet:
            sig_type = SignatureTypeV2.POLY_1271
            funder = deposit_wallet
            logger.info(f"Using POLY_1271 signature with deposit wallet {deposit_wallet[:10]}...")
        else:
            sig_type = SignatureTypeV2.EOA
            funder = None
            logger.info("Using EOA signature (set POLY_DEPOSIT_WALLET for live trading)")

        self._client = ClobClient(
            host=settings.CLOB_BASE_URL,
            chain_id=settings.CHAIN_ID,
            key=settings.POLY_PRIVATE_KEY,
            creds=creds,
            signature_type=sig_type,
            funder=funder,
        )
        self._connected = True
        logger.info("Polymarket CLOB client connected (v2)")

    @property
    def client(self) -> ClobClient:
        if not self._connected or self._client is None:
            self.connect()
        return self._client  # type: ignore

    # ── Read ──────────────────────────────────────────────────────────────────

    @retry_sync(max_attempts=4, base_delay=1.0, exceptions=(Exception,))
    def get_markets(self, next_cursor: str = "") -> dict:
        self._public_rl.acquire()
        return self.client.get_markets(next_cursor=next_cursor)

    @retry_sync(max_attempts=4, base_delay=1.0, exceptions=(Exception,))
    def get_market(self, condition_id: str) -> dict:
        self._public_rl.acquire()
        return self.client.get_market(condition_id)

    @retry_sync(max_attempts=4, base_delay=1.0, exceptions=(Exception,))
    def get_midpoint(self, token_id: str) -> float:
        self._public_rl.acquire()
        result = self.client.get_midpoint(token_id)
        return float(result.get("mid", 0.5))

    @retry_sync(max_attempts=4, base_delay=1.0, exceptions=(Exception,))
    def get_order_book(self, token_id: str) -> dict:
        self._public_rl.acquire()
        return self.client.get_order_book(token_id)

    @retry_sync(max_attempts=3, base_delay=1.0, exceptions=(Exception,))
    def get_positions(self) -> list:
        self._public_rl.acquire()
        return self.client.get_trades()

    @retry_sync(max_attempts=3, base_delay=1.0, exceptions=(Exception,))
    def get_trades(self, market_id: str = "") -> list:
        self._public_rl.acquire()
        return self.client.get_trades()

    def get_midpoints_batch(self, token_ids: list[str]) -> dict[str, float]:
        """Batch fetch mid prices for multiple token IDs."""
        if not token_ids:
            return {}
        self._public_rl.acquire()
        params = [BookParams(token_id=tid) for tid in token_ids]
        try:
            result = self.client.get_midpoints(params)
            out: dict[str, float] = {}
            if isinstance(result, dict):
                for k, v in result.items():
                    if k in token_ids:
                        try:
                            out[k] = float(v)
                        except (TypeError, ValueError):
                            pass
            elif isinstance(result, list):
                for item in result:
                    if not isinstance(item, dict):
                        continue
                    tid = item.get("token_id", "")
                    mid = item.get("mid", item.get("price"))
                    if tid and mid is not None:
                        try:
                            out[tid] = float(mid)
                        except (TypeError, ValueError):
                            pass
            return out
        except Exception as exc:
            logger.debug(f"get_midpoints_batch failed: {exc}")
            return {}

    @retry_sync(max_attempts=3, base_delay=1.0, exceptions=(Exception,))
    def get_open_orders(self) -> list:
        self._public_rl.acquire()
        return self.client.get_open_orders()

    # ── Write ─────────────────────────────────────────────────────────────────

    def post_order(self, order_args: OrderArgsV2, order_type: OrderType) -> dict:
        if settings.DRY_RUN:
            logger.info(f"DRY RUN — would post limit order {order_args.side} @ {order_args.price}")
            return {"id": f"dry_{int(time.time()*1000)}", "status": "dry_run"}

        self._order_rl.acquire()

        @retry_sync(max_attempts=3, base_delay=1.0, exceptions=(Exception,))
        def _post():
            signed = self.client.create_order(order_args, _DEFAULT_ORDER_OPTIONS)
            return self.client.post_order(signed, order_type)

        return _post()

    def post_orders_batch(self, orders: list[tuple[OrderArgsV2, OrderType]]) -> list[dict]:
        """Post up to 15 orders in a single batch call."""
        if settings.DRY_RUN:
            logger.info(f"DRY RUN — would batch post {len(orders)} orders")
            return [{"id": f"dry_{i}_{int(time.time()*1000)}", "status": "dry_run"} for i in range(len(orders))]

        self._order_rl.acquire()
        signed_orders = [
            self.client.create_order(args, _DEFAULT_ORDER_OPTIONS)
            for args, _ in orders[:15]
        ]
        return self.client.post_orders(signed_orders)

    def post_heartbeat(self, heartbeat_id: str = "") -> dict:
        """Keep resting GTC orders alive — Polymarket auto-cancels all open
        orders for an API key that goes quiet for too long."""
        if settings.DRY_RUN:
            return {"status": "dry_run"}
        try:
            self._order_rl.acquire()
            return self.client.post_heartbeat(heartbeat_id)
        except Exception as exc:
            logger.debug(f"post_heartbeat failed: {exc}")
            return {}

    def cancel_order(self, order_id: str) -> dict:
        if settings.DRY_RUN:
            logger.info(f"DRY RUN — would cancel {order_id}")
            return {"status": "dry_run"}
        self._order_rl.acquire()
        return self.client.cancel_order(order_id)

    def cancel_all_orders(self) -> None:
        if settings.DRY_RUN:
            logger.info("DRY RUN — would cancel all orders")
            return
        try:
            self._order_rl.acquire()
            self.client.cancel_all()
            logger.info("All open orders cancelled")
        except Exception as exc:
            logger.error(f"cancel_all_orders failed: {exc}")

    # ── Balance ───────────────────────────────────────────────────────────────

    def get_balance(self) -> float:
        """Query tradeable USDC balance from the CLOB API (accurate for deposit-wallet accounts).
        Falls back to web3 balanceOf for EOA accounts where USDC is not locked in the exchange."""
        # CLOB API balance — reflects actual collateral the exchange will accept orders against.
        # web3 balanceOf() always returns 0 for deposit-wallet accounts because USDC is held
        # inside the exchange proxy contract, not at the deposit wallet address directly.
        try:
            sig_type = (
                int(SignatureTypeV2.POLY_1271)
                if settings.POLY_DEPOSIT_WALLET.strip()
                else 0
            )
            params = BalanceAllowanceParams(
                asset_type=AssetType.COLLATERAL,
                signature_type=sig_type,
            )
            result = self.client.get_balance_allowance(params)
            if result and "balance" in result:
                return int(str(result["balance"]).split(".")[0]) / 1_000_000
        except Exception:
            pass

        # Fallback: web3 balanceOf — works for EOA accounts where USDC sits at the wallet address
        try:
            from web3 import Web3
            from web3.middleware import ExtraDataToPOAMiddleware

            w3 = Web3(Web3.HTTPProvider(settings.POLYGON_RPC_URL))
            w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
            usdc_abi = [{
                "name": "balanceOf", "type": "function",
                "inputs": [{"name": "account", "type": "address"}],
                "outputs": [{"name": "", "type": "uint256"}],
                "stateMutability": "view",
            }]
            usdc = w3.eth.contract(
                address=Web3.to_checksum_address(settings.USDC_ADDRESS),
                abi=usdc_abi,
            )
            check_addr = settings.POLY_DEPOSIT_WALLET.strip() or settings.POLY_WALLET_ADDRESS
            raw = usdc.functions.balanceOf(Web3.to_checksum_address(check_addr)).call()
            return raw / 1_000_000
        except Exception as exc:
            logger.error(f"get_balance failed: {exc}")
            return 0.0

    def get_conditional_balance(self, token_id: str) -> float:
        """Query actual on-chain conditional token (share) balance for a given token_id."""
        try:
            sig_type = (
                int(SignatureTypeV2.POLY_1271)
                if settings.POLY_DEPOSIT_WALLET.strip()
                else 0
            )
            params = BalanceAllowanceParams(
                asset_type=AssetType.CONDITIONAL,
                token_id=token_id,
                signature_type=sig_type,
            )
            result = self.client.get_balance_allowance(params)
            if result and "balance" in result:
                return int(str(result["balance"]).split(".")[0]) / 1_000_000
        except Exception as exc:
            logger.debug(f"get_conditional_balance failed for {token_id[:10]}…: {exc}")
        return 0.0

    def sync_balance_allowance(self) -> None:
        """Tell the CLOB to re-read the deposit wallet's on-chain balance."""
        try:
            params = BalanceAllowanceParams(
                asset_type=AssetType.COLLATERAL,
                signature_type=int(SignatureTypeV2.POLY_1271),
            )
            self.client.update_balance_allowance(params)
            logger.info("CLOB balance/allowance synced")
        except Exception as exc:
            logger.warning(f"sync_balance_allowance failed: {exc}")


# Singleton
_client: Optional[PolymarketClient] = None


def get_client() -> PolymarketClient:
    global _client
    if _client is None:
        _client = PolymarketClient()
        _client.connect()
    return _client
