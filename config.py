"""
Configuration module for IB Trading Bot.
Contains all hard-coded constants and settings.
"""

# Trading Configuration

# Multi-Symbol Trading Configuration
SYMBOLS = ['SPY']  # Multiple symbols to trade simultaneously
SECURITY_TYPE = 'US Equity'  # Alpaca uses 'US Equity' for stocks
EXCHANGE = 'NASDAQ'  # Primary exchange
CURRENCY = 'USD'

# Per-Symbol Position Limits (can be customized per symbol)
SYMBOL_MAX_SHARES = {
    'SPY': 2
}

# Default max shares if symbol not in dict
DEFAULT_MAX_SHARES = 2

# Portfolio-level risk limits
MAX_TOTAL_EXPOSURE = 2  # Maximum total shares across all symbols
MAX_PORTFOLIO_VALUE_PCT = 0.95  # Use max 95% of available capital

# Timezone
TIMEZONE = 'America/New_York'



# US Equity Trading Hours
# Regular: 9:30 AM to 4:00 PM Eastern
MARKET_OPEN = 9.5   # 9:30 AM Eastern
MARKET_CLOSE = 16.0 # 4:00 PM Eastern


# Main Loop
LOOP_INTERVAL = 300  # seconds


# Historical Data
MIN_BARS = 30  # minimum bars for EMA calculation
BAR_SIZE = '5Min'  # Alpaca uses '5Min' for 5-minute bars


# Order Execution Timeouts (optimized for faster execution)
TIMEOUT_AGGRESSIVE = 10  # seconds before aggressive limit order (reduced from 15)
TIMEOUT_MARKET = 20      # seconds before market order (reduced from 30)


# Alpaca API configuration will be loaded from .env

# EMA Periods (can be customized per symbol)
SYMBOL_EMA_PARAMS = {
    'DEFAULT': {'fast': 3, 'medium': 8, 'slow': 13},
}

# Default EMA Periods (used if not defined in SYMBOL_EMA_PARAMS)
EMA_FAST = 3
EMA_MEDIUM = 8
EMA_SLOW = 13

# Advanced Strategy Parameters
ENABLE_STOP_LOSS = True
STOP_LOSS_PCT = 0.02  # 2% stop loss
ENABLE_TRAILING_STOP = True
TRAILING_STOP_PCT = 0.015  # 1.5% trailing stop
ENABLE_PROFIT_TARGET = True
PROFIT_TARGET_PCT = 0.03  # 3% profit target

# Signal Confirmation Parameters
MIN_EMA_SEPARATION = 0.0001  # Minimum separation between EMAs to generate signal (0.01%)
VOLUME_CONFIRMATION = False  # Require volume confirmation
MIN_VOLUME_RATIO = 1.0  # Current volume should be 1.0x of average volume

# PnL Configuration
# No multiplier needed for stocks

# Logging
LOG_DIR = 'logs'
LOG_FILE_PREFIX = 'bot'


