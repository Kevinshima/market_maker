"""Central configuration — all settings loaded from environment / .env file."""
import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env from project root
load_dotenv(Path(__file__).parent.parent / ".env")


def _bool(key: str, default: bool = False) -> bool:
    return os.getenv(key, str(default)).lower() in ("true", "1", "yes")


def _int(key: str, default: int = 0) -> int:
    return int(os.getenv(key, str(default)))


def _float(key: str, default: float = 0.0) -> float:
    v = os.getenv(key, "").strip()
    return float(v) if v else default


# ── Polymarket ────────────────────────────────────────────────────────────────
POLY_PRIVATE_KEY: str = os.getenv("POLY_PRIVATE_KEY", "")
POLY_WALLET_ADDRESS: str = os.getenv("POLY_WALLET_ADDRESS", "")   # EOA signer
POLY_DEPOSIT_WALLET: str = os.getenv("POLY_DEPOSIT_WALLET", "")   # proxy funder (new accounts)
POLY_API_KEY: str = os.getenv("POLY_API_KEY", "")
POLY_API_SECRET: str = os.getenv("POLY_API_SECRET", "")
POLY_API_PASSPHRASE: str = os.getenv("POLY_API_PASSPHRASE", "")

CLOB_BASE_URL: str = "https://clob.polymarket.com"
GAMMA_API_URL: str = "https://gamma-api.polymarket.com"
DATA_API_URL: str = "https://data-api.polymarket.com"
WS_URL: str = "wss://ws-subscriptions-clob.polymarket.com/ws/market"

# ── Exchange APIs ─────────────────────────────────────────────────────────────
BINANCE_API_KEY: str = os.getenv("BINANCE_API_KEY", "")
BINANCE_API_SECRET: str = os.getenv("BINANCE_API_SECRET", "")

# ── AI / News ─────────────────────────────────────────────────────────────────
ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
NEWS_API_KEY: str = os.getenv("NEWS_API_KEY", "")

# ── Dashboard ─────────────────────────────────────────────────────────────────
DASHBOARD_PORT: int = _int("DASHBOARD_PORT", 8088)
DASHBOARD_HOST: str = os.getenv("DASHBOARD_HOST", "0.0.0.0")

# ── Redis ─────────────────────────────────────────────────────────────────────
REDIS_URL: str = os.getenv("REDIS_URL", "redis://localhost:6379")

# ── Risk Management ───────────────────────────────────────────────────────────
DAILY_LOSS_CAP_USDC: float = _float("DAILY_LOSS_CAP_USDC", 500.0)
MAX_POSITION_SIZE_USDC: float = _float("MAX_POSITION_SIZE_USDC", 2000.0)
MAX_OPEN_ORDERS: int = _int("MAX_OPEN_ORDERS", 20)

# ── Strategy Toggle ───────────────────────────────────────────────────────────
LATENCY_ARB_ENABLED: bool = _bool("LATENCY_ARB_ENABLED", True)

# ── Logging ───────────────────────────────────────────────────────────────────
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
LOG_FILE: str = os.getenv("LOG_FILE", "logs/bot.log")

# ── Dry Run ───────────────────────────────────────────────────────────────────
DRY_RUN: bool = _bool("DRY_RUN", False)

# ── Trading Fees ──────────────────────────────────────────────────────────────
# Polymarket CLOB taker fee for FOK market orders (~2%).
TAKER_FEE_RATE: float = _float("TAKER_FEE_RATE", 0.020)

# ── Blockchain ────────────────────────────────────────────────────────────────
POLYGON_RPC_URL: str = os.getenv("POLYGON_RPC_URL", "https://polygon-bor-rpc.publicnode.com")
CHAIN_ID: int = 137
# Native USDC on Polygon (Circle's canonical contract — what Polymarket uses)
USDC_ADDRESS: str = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
# On-chain contract addresses (never change on Polygon mainnet)
CLOB_EXCHANGE_ADDRESS: str = "0xE111180000d2663C0091e4f400237545B87B996B"
CTF_ADDRESS: str = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"

# ── Profile / Runtime ─────────────────────────────────────────────────────────
ACTIVE_PROFILE: str = os.getenv("ACTIVE_PROFILE", "latency")
DB_PATH: str = os.getenv("DB_PATH", "data/polymarket.db")

# ── Telegram Alerting ────────────────────────────────────────────────────────
TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")

# ── SOL Market ────────────────────────────────────────────────────────────────
SOL_LAB_ENABLED: bool = _bool("SOL_LAB_ENABLED", True)

SOL_5M_MID_PRICE_MIN: float = _float("SOL_5M_MID_PRICE_MIN", 0.42)
SOL_5M_MID_PRICE_MAX: float = _float("SOL_5M_MID_PRICE_MAX", 0.58)
SOL_15M_MID_PRICE_MIN: float = _float("SOL_15M_MID_PRICE_MIN", 0.42)
SOL_15M_MID_PRICE_MAX: float = _float("SOL_15M_MID_PRICE_MAX", 0.58)
SOL_OB_MIN_IMBALANCE: float = _float("SOL_OB_MIN_IMBALANCE", 0.22)
SOL_OB_SIZE_STRONG: float = _float("SOL_OB_SIZE_STRONG", 1.50)
SOL_5M_MOMENTUM_MULT: float = _float("SOL_5M_MOMENTUM_MULT", 1.2)
SOL_TREND_FILTER_MIN_SLOPE: float = _float("SOL_TREND_FILTER_MIN_SLOPE", 0.003)
SOL_CONFIRMED_BLOCKED: bool = _bool("SOL_CONFIRMED_BLOCKED", True)
SOL_FT_MAX_TREND_AGE: int = _int("SOL_FT_MAX_TREND_AGE", 7200)

# ── XRP Market ────────────────────────────────────────────────────────────────
XRP_LAB_ENABLED: bool = _bool("XRP_LAB_ENABLED", True)

XRP_5M_MID_PRICE_MIN: float = _float("XRP_5M_MID_PRICE_MIN", 0.40)
XRP_5M_MID_PRICE_MAX: float = _float("XRP_5M_MID_PRICE_MAX", 0.58)
XRP_15M_MID_PRICE_MIN: float = _float("XRP_15M_MID_PRICE_MIN", 0.42)
XRP_15M_MID_PRICE_MAX: float = _float("XRP_15M_MID_PRICE_MAX", 0.58)
XRP_OB_MIN_IMBALANCE: float = _float("XRP_OB_MIN_IMBALANCE", 0.20)
XRP_OB_SIZE_STRONG: float = _float("XRP_OB_SIZE_STRONG", 1.50)
XRP_5M_MOMENTUM_MULT: float = _float("XRP_5M_MOMENTUM_MULT", 1.2)
XRP_TREND_FILTER_MIN_SLOPE: float = _float("XRP_TREND_FILTER_MIN_SLOPE", 0.003)
XRP_CONFIRMED_ALLOWED_HOURS: str = os.getenv("XRP_CONFIRMED_ALLOWED_HOURS", "9-12,18-24")
XRP_FT_MAX_TREND_AGE: int = _int("XRP_FT_MAX_TREND_AGE", 7200)

# ── BTC Market ────────────────────────────────────────────────────────────────
BTC_LAB_ENABLED: bool = _bool("BTC_LAB_ENABLED", True)

BTC_5M_MID_PRICE_MIN: float = _float("BTC_5M_MID_PRICE_MIN", 0.45)
BTC_5M_MID_PRICE_MAX: float = _float("BTC_5M_MID_PRICE_MAX", 0.60)
BTC_15M_MID_PRICE_MIN: float = _float("BTC_15M_MID_PRICE_MIN", 0.52)
BTC_15M_MID_PRICE_MAX: float = _float("BTC_15M_MID_PRICE_MAX", 0.60)
BTC_15M_CONFIRMED_RANGE_A_MIN: float = _float("BTC_15M_CONFIRMED_RANGE_A_MIN", 0.52)
BTC_15M_CONFIRMED_RANGE_A_MAX: float = _float("BTC_15M_CONFIRMED_RANGE_A_MAX", 0.55)
BTC_15M_CONFIRMED_RANGE_B_MIN: float = _float("BTC_15M_CONFIRMED_RANGE_B_MIN", 0.60)
BTC_15M_CONFIRMED_RANGE_C_MIN: float = _float("BTC_15M_CONFIRMED_RANGE_C_MIN", 0.45)
BTC_15M_CONFIRMED_RANGE_C_MAX: float = _float("BTC_15M_CONFIRMED_RANGE_C_MAX", 0.52)
BTC_15M_CONFIRMED_RANGE_C_MAX_TREND_AGE: int = _int("BTC_15M_CONFIRMED_RANGE_C_MAX_TREND_AGE", 900)
BTC_OB_MIN_IMBALANCE: float = _float("BTC_OB_MIN_IMBALANCE", 0.20)
BTC_OB_FASTTRACK_MAX: float = _float("BTC_OB_FASTTRACK_MAX", 0.80)
BTC_OB_SIZE_STRONG: float = _float("BTC_OB_SIZE_STRONG", 1.50)
BTC_5M_MOMENTUM_MULT: float = _float("BTC_5M_MOMENTUM_MULT", 1.0)
BTC_TREND_FILTER_MIN_SLOPE: float = _float("BTC_TREND_FILTER_MIN_SLOPE", 0.003)
BTC_FT_DANGER_ZONE_MIN_SECS: int = _int("BTC_FT_DANGER_ZONE_MIN_SECS", 300)
BTC_FT_DANGER_ZONE_MAX_SECS: int = _int("BTC_FT_DANGER_ZONE_MAX_SECS", 600)
BTC_CONFIRMED_TREND_AGE_BLOCK_MIN: int = _int("BTC_CONFIRMED_TREND_AGE_BLOCK_MIN", 3600)
BTC_CONFIRMED_TREND_AGE_BLOCK_MAX: int = _int("BTC_CONFIRMED_TREND_AGE_BLOCK_MAX", 7200)
BTC_MIN_SECS_TREND_CONFIRMED: int = _int("BTC_MIN_SECS_TREND_CONFIRMED", 300)
BTC_FT_MAX_MOMENTUM: float = _float("BTC_FT_MAX_MOMENTUM", 0.0050)
BTC_FT_MAX_TREND_AGE: int = _int("BTC_FT_MAX_TREND_AGE", 7200)
BTC_CONFIRMED_MAX_MOMENTUM: float = _float("BTC_CONFIRMED_MAX_MOMENTUM", 0.0030)
BTC_CONSEC_LOSS_PAUSE: int = _int("BTC_CONSEC_LOSS_PAUSE", 3)
BTC_CONFIRMED_MIN_CVD: float = _float("BTC_CONFIRMED_MIN_CVD", 0.25)

# ── ETH Market ────────────────────────────────────────────────────────────────
ETH_LAB_ENABLED: bool = _bool("ETH_LAB_ENABLED", True)

ETH_5M_MID_PRICE_MIN: float = _float("ETH_5M_MID_PRICE_MIN", 0.52)
ETH_5M_MID_PRICE_MAX: float = _float("ETH_5M_MID_PRICE_MAX", 0.60)
ETH_15M_MID_PRICE_MIN_CONFIRMED: float = _float("ETH_15M_MID_PRICE_MIN_CONFIRMED", 0.45)
ETH_15M_MID_PRICE_MAX_CONFIRMED: float = _float("ETH_15M_MID_PRICE_MAX_CONFIRMED", 0.52)
ETH_15M_MID_PRICE_MIN_FASTTRACK: float = _float("ETH_15M_MID_PRICE_MIN_FASTTRACK", 0.52)
ETH_15M_MID_PRICE_MAX_FASTTRACK: float = _float("ETH_15M_MID_PRICE_MAX_FASTTRACK", 0.60)
ETH_OB_MIN_IMBALANCE_CONFIRMED: float = _float("ETH_OB_MIN_IMBALANCE_CONFIRMED", 0.60)
ETH_OB_MIN_IMBALANCE_FASTTRACK: float = _float("ETH_OB_MIN_IMBALANCE_FASTTRACK", 0.40)
ETH_OB_MIN_IMBALANCE: float = _float("ETH_OB_MIN_IMBALANCE", 0.20)
ETH_OB_SIZE_STRONG: float = _float("ETH_OB_SIZE_STRONG", 1.50)
ETH_5M_MOMENTUM_MULT: float = _float("ETH_5M_MOMENTUM_MULT", 1.0)
ETH_TREND_FILTER_MIN_SLOPE: float = _float("ETH_TREND_FILTER_MIN_SLOPE", 0.003)
ETH_FT_TOO_FRESH_SECS: int = _int("ETH_FT_TOO_FRESH_SECS", 300)
ETH_CONFIRMED_TREND_AGE_MAX: int = _int("ETH_CONFIRMED_TREND_AGE_MAX", 7200)
ETH_FT_MAX_MOMENTUM: float = _float("ETH_FT_MAX_MOMENTUM", 0.0050)
ETH_CONSEC_LOSS_PAUSE: int = _int("ETH_CONSEC_LOSS_PAUSE", 1)
ETH_FT_CVD_DISABLED: bool = _bool("ETH_FT_CVD_DISABLED", True)

# ── Latency Arb ───────────────────────────────────────────────────────────────
LAB_BASE_SIZE_USDC: float = _float("LAB_BASE_SIZE_USDC", 50.0)
LAB_MOMENTUM_THRESHOLD: float = _float("LAB_MOMENTUM_THRESHOLD", 0.0010)
LAB_POLL_INTERVAL: float = _float("LAB_POLL_INTERVAL", 0.5)
LAB_MAX_CONCURRENT_POSITIONS: int = _int("LAB_MAX_CONCURRENT_POSITIONS", 6)
LAB_MAX_CONCURRENT_POSITIONS_5M: int = _int("LAB_MAX_CONCURRENT_POSITIONS_5M", LAB_MAX_CONCURRENT_POSITIONS)
LAB_MAX_CONCURRENT_POSITIONS_15M: int = _int("LAB_MAX_CONCURRENT_POSITIONS_15M", LAB_MAX_CONCURRENT_POSITIONS)
LAB_WINDOWS: list[int] = [int(w) for w in os.getenv("LAB_WINDOWS", "5,15").split(",")]
LAB_15M_CONFIRM_SECONDS: int = _int("LAB_15M_CONFIRM_SECONDS", 45)
LAB_15M_CONFIRM_RETENTION: float = _float("LAB_15M_CONFIRM_RETENTION", 0.6)
LAB_15M_FASTTRACK_MULTIPLIER: float = _float("LAB_15M_FASTTRACK_MULTIPLIER", 1.4)
LAB_15M_CONFIRMATION_MARGIN: float = _float("LAB_15M_CONFIRMATION_MARGIN", 0.10)
LAB_OB_IMBALANCE_ENABLED: bool = _bool("LAB_OB_IMBALANCE_ENABLED", True)
LAB_OB_IMBALANCE_THRESHOLD: float = _float("LAB_OB_IMBALANCE_THRESHOLD", 0.10)
LAB_OB_SIZING_ENABLED: bool = _bool("LAB_OB_SIZING_ENABLED", True)
LAB_OB_SIZE_WEAK: float = _float("LAB_OB_SIZE_WEAK", 0.50)
LAB_OB_SIZE_STRONG: float = _float("LAB_OB_SIZE_STRONG", 1.50)
LAB_OB_STRONG_THRESHOLD: float = _float("LAB_OB_STRONG_THRESHOLD", 0.60)
OB_MIN_IMBALANCE: float = _float("OB_MIN_IMBALANCE", 0.20)
EVENING_OB_MIN_IMBALANCE: float = _float("EVENING_OB_MIN_IMBALANCE", 0.30)
EVENING_HOURS_START: int = _int("EVENING_HOURS_START", 18)

# ── CVD — trade-based taker OFI ───────────────────────────────────────────────
LAB_CVD_ENABLED: bool = _bool("LAB_CVD_ENABLED", True)
LAB_CVD_WINDOW_SECS: float = _float("LAB_CVD_WINDOW_SECS", 10.0)
LAB_CVD_STRONG_THRESHOLD: float = _float("LAB_CVD_STRONG_THRESHOLD", 0.25)
LAB_CVD_FASTTRACK_BLOCK_THRESHOLD: float = _float("LAB_CVD_FASTTRACK_BLOCK_THRESHOLD", 0.35)
LAB_MIN_ORACLE_LAG: float = _float("LAB_MIN_ORACLE_LAG", -999.0)
LAB_RESOLUTION_ARB_ENABLED: bool = _bool("LAB_RESOLUTION_ARB_ENABLED", True)
LAB_RESOLUTION_SECS_REMAINING: float = _float("LAB_RESOLUTION_SECS_REMAINING", 120.0)
LAB_RESOLUTION_MIN_BINANCE_MOVE: float = _float("LAB_RESOLUTION_MIN_BINANCE_MOVE", 0.003)
LAB_RESOLUTION_MIN_MID: float = _float("LAB_RESOLUTION_MIN_MID", 0.62)
LAB_RESOLUTION_MAX_MID: float = _float("LAB_RESOLUTION_MAX_MID", 0.85)
TREND_FILTER_ENABLED: bool = _bool("TREND_FILTER_ENABLED", True)
TREND_FILTER_TICKS: int = _int("TREND_FILTER_TICKS", 20)
TREND_FILTER_MIN_SLOPE: float = _float("TREND_FILTER_SLOPE", 0.003)
LAB_15M_MID_PRICE_MIN: float = _float("LAB_15M_MID_PRICE_MIN", 0.45)
LAB_15M_MID_PRICE_MAX: float = _float("LAB_15M_MID_PRICE_MAX", 0.62)
LAB_5M_MID_PRICE_MIN: float = _float("LAB_5M_MID_PRICE_MIN", 0.40)
LAB_5M_MID_PRICE_MAX: float = _float("LAB_5M_MID_PRICE_MAX", 0.58)
LAB_PRICE_MULT: float = _float("LAB_PRICE_MULT", 0.5)

LAB_CROSS_ASSET_VALIDATOR: str = os.getenv("LAB_CROSS_ASSET_VALIDATOR", "BTC")

# ── Regime Gate — volatility ratio + liquidation cascade ─────────────────────
VOL_RATIO_ELEVATED: float = _float("VOL_RATIO_ELEVATED", 1.5)
VOL_RATIO_HIGH:     float = _float("VOL_RATIO_HIGH",     2.5)
VOL_RATIO_CRASH:    float = _float("VOL_RATIO_CRASH",    3.5)

# ── Liquidation cascade gate ──────────────────────────────────────────────────
LIQ_CASCADE_PAUSE_SECS:     int   = _int("LIQ_CASCADE_PAUSE_SECS",   900)
LIQ_CASCADE_WINDOW_SECS:    float = _float("LIQ_CASCADE_WINDOW_SECS", 300.0)
LIQ_CASCADE_BTC_USD:        float = _float("LIQ_CASCADE_BTC_USD",  20_000_000.0)
LIQ_CASCADE_ETH_USD:        float = _float("LIQ_CASCADE_ETH_USD",   5_000_000.0)
LIQ_CASCADE_XRP_USD:        float = _float("LIQ_CASCADE_XRP_USD",   3_000_000.0)
LIQ_CASCADE_SOL_USD:        float = _float("LIQ_CASCADE_SOL_USD",   2_000_000.0)

# ── Signal Quality Gates (OBI / CVD / Volume Spike / Chainlink Lag) ──────────
ENTRY_OBI_THRESHOLD: float = _float("ENTRY_OBI_THRESHOLD", 0.50)
ENTRY_CVD_THRESHOLD: float = _float("ENTRY_CVD_THRESHOLD", 0.25)
ENTRY_VOL_SPIKE_RATIO: float = _float("ENTRY_VOL_SPIKE_RATIO", 3.0)
CHAINLINK_LAG_GATE_PCT: float = _float("CHAINLINK_LAG_GATE_PCT", 0.0015)

# ── Latency Arb Active Exit ───────────────────────────────────────────────────
LAB_EXIT_ENABLED: bool = _bool("LAB_EXIT_ENABLED", True)

LAB_STOP_LOSS_PCT: float = _float("LAB_STOP_LOSS_PCT", 0.35)
LAB_TAKE_PROFIT_PCT: float = _float("LAB_TAKE_PROFIT_PCT", 0.50)

# ── Trailing exit ─────────────────────────────────────────────────────────────
LAB_TRAIL_NORMAL:         float = _float("LAB_TRAIL_NORMAL",         0.10)
LAB_TRAIL_HIGH:           float = _float("LAB_TRAIL_HIGH",            0.08)
LAB_TRAIL_HOLD:           float = _float("LAB_TRAIL_HOLD",            0.05)
LAB_TRAIL_HIGH_THRESHOLD: float = _float("LAB_TRAIL_HIGH_THRESHOLD",  0.85)
LAB_TRAIL_HOLD_THRESHOLD: float = _float("LAB_TRAIL_HOLD_THRESHOLD",  0.93)
LAB_TRAIL_FLOOR_PCT:      float = _float("LAB_TRAIL_FLOOR_PCT",       0.30)

# Per-asset trail overrides (fall back to global values when not set)
SOL_TRAIL_NORMAL: float = _float("SOL_TRAIL_NORMAL", 0.10)
SOL_TRAIL_HIGH:   float = _float("SOL_TRAIL_HIGH",   0.08)
SOL_TRAIL_HOLD:   float = _float("SOL_TRAIL_HOLD",   0.05)

# ── Latency Arb Entry Guards ──────────────────────────────────────────────────
LAB_CONSEC_LOSS_PAUSE: int = _int("LAB_CONSEC_LOSS_PAUSE", 3)
LAB_CONSEC_LOSS_PAUSE_SECS: int = _int("LAB_CONSEC_LOSS_PAUSE_SECS", 900)

LAB_CIRCUIT_BREAKER_LOSSES:     int = _int("LAB_CIRCUIT_BREAKER_LOSSES",     4)
LAB_CIRCUIT_BREAKER_PAUSE_SECS: int = _int("LAB_CIRCUIT_BREAKER_PAUSE_SECS", 900)

LAB_STARTUP_LOCKOUT_SECS: int = _int("LAB_STARTUP_LOCKOUT_SECS", 300)
LAB_MIN_SECS_TREND_CONFIRMED: int = _int("LAB_MIN_SECS_TREND_CONFIRMED", 900)
LAB_STALE_FLAT_OVERNIGHT_SECS: int = _int("LAB_STALE_FLAT_OVERNIGHT_SECS", 3600)

# ── Market Maker — 5-minute crypto updown quoting (SOL/XRP/BTC/ETH) ──────────
MARKET_MAKER_ENABLED: bool = _bool("MARKET_MAKER_ENABLED", False)

MM_SOL_ENABLED: bool = _bool("MM_SOL_ENABLED", True)
MM_XRP_ENABLED: bool = _bool("MM_XRP_ENABLED", True)
MM_BTC_ENABLED: bool = _bool("MM_BTC_ENABLED", True)
MM_ETH_ENABLED: bool = _bool("MM_ETH_ENABLED", True)

# Quote sizing — deliberately small. Each side of each quote locks this much
# USDC as collateral; keep it well under MAX_POSITION_SIZE_USDC.
MM_QUOTE_SIZE_USDC: float = _float("MM_QUOTE_SIZE_USDC", 2.0)

# Hard inventory cap per token (USDC notional). Quoting the side that would
# grow inventory further is suppressed once this is reached.
MM_MAX_INVENTORY_USDC: float = _float("MM_MAX_INVENTORY_USDC", 8.0)
# Max price-skew applied to bid/ask as inventory approaches the cap.
MM_MAX_SKEW: float = _float("MM_MAX_SKEW", 0.03)

# Spread — floor / target / ceiling in price units (1.00 = $1.00 = 100c)
MM_MIN_SPREAD: float = _float("MM_MIN_SPREAD", 0.04)
MM_BASE_SPREAD: float = _float("MM_BASE_SPREAD", 0.05)
MM_MAX_SPREAD: float = _float("MM_MAX_SPREAD", 0.20)

# Quote lifecycle
MM_QUOTE_REFRESH_SECS: float = _float("MM_QUOTE_REFRESH_SECS", 15.0)
# Re-quote early (before the refresh interval) once fair value drifts this far
# from the currently-resting quote's center — keeps us from getting picked off
# by a fast-moving mid between refresh cycles.
MM_REQUOTE_DRIFT: float = _float("MM_REQUOTE_DRIFT", 0.015)

# Window-timing gates (5-minute = 300s window).
# Don't quote in the first N seconds — price discovery is too chaotic right
# after a new window opens (this mirrors the same problem latency_arb guards
# against with its trend warmup).
MM_WARMUP_SECS: float = _float("MM_WARMUP_SECS", 45.0)
# Pull all quotes entirely once fewer than this many seconds remain —
# resolution risk: a fill here can never be rebalanced.
MM_PULL_BEFORE_EXPIRY_SECS: float = _float("MM_PULL_BEFORE_EXPIRY_SECS", 60.0)
# Start linearly widening the spread once fewer than this many seconds remain.
MM_WIDEN_BEFORE_EXPIRY_SECS: float = _float("MM_WIDEN_BEFORE_EXPIRY_SECS", 120.0)
# Spread multiplier reached at the instant MM_PULL_BEFORE_EXPIRY_SECS hits
# (widening ramps linearly from 1.0x at MM_WIDEN_BEFORE_EXPIRY_SECS up to this
# value, then quotes are pulled outright).
MM_EXPIRY_SPREAD_MULT: float = _float("MM_EXPIRY_SPREAD_MULT", 2.5)

# Only quote while the market is genuinely two-sided. Outside this band the
# crowd has effectively decided the outcome — there is no spread to capture,
# only one-way adverse-selection risk.
MM_MID_PRICE_MIN: float = _float("MM_MID_PRICE_MIN", 0.30)
MM_MID_PRICE_MAX: float = _float("MM_MID_PRICE_MAX", 0.70)

# Oracle-lag quote protection — reuses the same Binance-momentum signal
# latency_arb uses as an entry trigger, but here it's a PULL guard: when
# Binance has just moved fast, an informed trader can pick off our resting
# quotes before Polymarket reprices. Pull quotes immediately, wait, requote
# at the new fair value — turning the oracle-lag detector from an entry
# signal into a defensive one.
MM_PULL_MOMENTUM_THRESHOLD: float = _float("MM_PULL_MOMENTUM_THRESHOLD", 0.0006)
MM_PULL_COOLDOWN_SECS: float = _float("MM_PULL_COOLDOWN_SECS", 20.0)

# CLOB heartbeat — Polymarket auto-cancels ALL resting orders if it doesn't
# receive a heartbeat within its window. Required for any strategy that rests
# GTC orders on the book.
MM_HEARTBEAT_INTERVAL_SECS: float = _float("MM_HEARTBEAT_INTERVAL_SECS", 4.0)

# Risk
MM_MAX_CONCURRENT_MARKETS: int = _int("MM_MAX_CONCURRENT_MARKETS", 4)
MM_DAILY_LOSS_CAP_USDC: float = _float("MM_DAILY_LOSS_CAP_USDC", 10.0)
MM_CONSEC_LOSS_PAUSE: int = _int("MM_CONSEC_LOSS_PAUSE", 4)
MM_CONSEC_LOSS_PAUSE_SECS: int = _int("MM_CONSEC_LOSS_PAUSE_SECS", 900)
