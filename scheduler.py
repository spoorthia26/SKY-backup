"""
Scheduler enforcing CME trading hours (US/Central).
"""

import logging
from datetime import datetime, time, timedelta
from typing import Callable
import pytz

import config

logger = logging.getLogger(__name__)


class Scheduler:
    """Trading hours scheduler with an injectable clock for testability."""

    def __init__(self, now_func: Callable[[], datetime] | None = None):
        self.tz = pytz.timezone(config.TIMEZONE)  # Timezone from config
        # Get current UTC time and convert to the scheduler's timezone
        self._now_func = now_func or (lambda: datetime.utcnow().replace(tzinfo=pytz.utc).astimezone(self.tz))
        self._dormant_until: datetime | None = None
        self.api = None

    def set_api(self, api):
        """Inject Alpaca REST API client."""
        self.api = api

    def now(self) -> datetime:
        # The _now_func is already configured to return a timezone-aware datetime in US/Eastern
        return self._now_func()

    # ----- Windows -----
    def is_market_open(self) -> bool:
        # Priority 1: Use Alpaca API if available (handles holidays/early closes)
        if self.api:
            try:
                clock = self.api.get_clock()
                return clock.is_open
            except Exception as e:
                logger.warning(f"Failed to fetch market clock from Alpaca: {e}. Falling back to local schedule.")
        
        # Priority 2: Local schedule fallback
        n = self.now()
        
        # Check if it's a weekday (Monday=0, Friday=4, Saturday=5, Sunday=6)
        if n.weekday() >= 5:  # Saturday or Sunday
            return False
        
        open_hour = int(config.MARKET_OPEN)
        open_min = int(round((config.MARKET_OPEN - open_hour) * 60))
        close_hour = int(config.MARKET_CLOSE)
        close_min = int(round((config.MARKET_CLOSE - close_hour) * 60))
        market_open = time(hour=open_hour, minute=open_min)
        market_close = time(hour=close_hour, minute=close_min)
        return market_open <= n.time() < market_close

    def allow_new_positions(self) -> bool:
        return self.is_market_open()

    def allow_order_management(self) -> bool:
        return self.is_market_open()

    def get_next_market_open(self) -> datetime:
        """Calculates the next market open datetime."""
        n = self.now()
        
        open_hour = int(config.MARKET_OPEN)
        open_min = int(round((config.MARKET_OPEN - open_hour) * 60))
        today_open = n.replace(hour=open_hour, minute=open_min, second=0, microsecond=0)
        
        # If today is a weekday and we are before open, return today's open
        if n.weekday() < 5 and n < today_open:
            return today_open
            
        # Otherwise, find the next weekday
        next_day = n + timedelta(days=1)
        while next_day.weekday() >= 5: # Skip Saturday (5) and Sunday (6)
            next_day += timedelta(days=1)
            
        return next_day.replace(hour=open_hour, minute=open_min, second=0, microsecond=0)
