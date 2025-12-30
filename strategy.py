"""
Trading strategy module.
Implements triple EMA crossover strategy (3, 8, 13 periods) with advanced optimizations.
Enhanced with comprehensive execution logging for debugging and monitoring.
"""

import logging
import pandas as pd
import numpy as np
import config
from logging_config import (log_function_call, log_calculation, log_state_change, 
                            log_decision, log_execution_step)

logger = logging.getLogger(__name__)


class Strategy:
    """Triple EMA crossover trading strategy with advanced profit optimizations."""
    
    def __init__(self, symbol: str = 'UNKNOWN'):
        """Initialize strategy with EMA periods."""
        self.symbol = symbol
        
        # Get EMA parameters for the symbol, with a fallback to default
        ema_params = config.SYMBOL_EMA_PARAMS.get(symbol, config.SYMBOL_EMA_PARAMS.get('DEFAULT'))
        self.ema_fast = ema_params['fast']
        self.ema_medium = ema_params['medium']
        self.ema_slow = ema_params['slow']
        
        self.bars = pd.DataFrame()
        self.emas = {}
        self.last_signal = None
        self.entry_price = None
        self.entry_side = None  # 'LONG' or 'SHORT'
        self.highest_price_since_entry = None
        self.lowest_price_since_entry = None
        
        logger.info(f"[{self.symbol}] Strategy initialized with EMA periods: {self.ema_fast}, {self.ema_medium}, {self.ema_slow}")
    
    def add_bar(self, bar):
        """
        Add a new bar to the data frame.
        
        Args:
            bar: Bar object from ib_insync
        """
        try:
            log_execution_step(logger, "Add Bar", "Adding new bar to strategy data", 
                             {"symbol": self.symbol, "bar_date": getattr(bar, 'date', 'N/A')})
            
            # Convert bar to DataFrame row
            bar_data = {
                'date': bar.date,
                'open': bar.open,
                'high': bar.high,
                'low': bar.low,
                'close': bar.close,
                'volume': bar.volume
            }
            
            # Create DataFrame if empty
            if self.bars.empty:
                self.bars = pd.DataFrame([bar_data])
                logger.debug(f"[{self.symbol}] Created initial DataFrame with first bar")
            else:
                # Append new bar
                new_bar = pd.DataFrame([bar_data])
                self.bars = pd.concat([self.bars, new_bar], ignore_index=True)
            
            logger.debug(f"[{self.symbol}] Added bar: {bar.date} - OHLCV: O={bar.open:.2f} H={bar.high:.2f} L={bar.low:.2f} C={bar.close:.2f} V={bar.volume}")
            log_calculation(logger, "Bar count after add", 
                          {"previous_count": len(self.bars) - 1}, 
                          len(self.bars))
            
        except Exception as e:
            logger.error(f"[{self.symbol}] Error adding bar: {e}")
            raise
    
    def calculate_emas(self):
        """Calculate EMAs using pandas."""
        try:
            log_execution_step(logger, "Calculate EMAs", "Starting EMA calculation", 
                             {"symbol": self.symbol, "bars_count": len(self.bars), 
                              "required_slow_period": self.ema_slow})
            
            if self.bars.empty or len(self.bars) < self.ema_slow:
                logger.warning(f"[{self.symbol}] Insufficient bars for EMA calculation: {len(self.bars)} < {self.ema_slow}")
                return False
            
            # Calculate closing prices
            closes = self.bars['close']
            logger.debug(f"[{self.symbol}] Extracted {len(closes)} closing prices for EMA calculation")
            
            # Calculate EMAs
            self.emas['ema_fast'] = closes.ewm(span=self.ema_fast, adjust=False).mean()
            self.emas['ema_medium'] = closes.ewm(span=self.ema_medium, adjust=False).mean()
            self.emas['ema_slow'] = closes.ewm(span=self.ema_slow, adjust=False).mean()
            
            # Get latest values
            current_fast = self.emas['ema_fast'].iloc[-1]
            current_medium = self.emas['ema_medium'].iloc[-1]
            current_slow = self.emas['ema_slow'].iloc[-1]
            
            log_calculation(logger, f"EMA Fast (period={self.ema_fast})", 
                          {"data_points": len(closes), "period": self.ema_fast}, 
                          f"{current_fast:.4f}")
            log_calculation(logger, f"EMA Medium (period={self.ema_medium})", 
                          {"data_points": len(closes), "period": self.ema_medium}, 
                          f"{current_medium:.4f}")
            log_calculation(logger, f"EMA Slow (period={self.ema_slow})", 
                          {"data_points": len(closes), "period": self.ema_slow}, 
                          f"{current_slow:.4f}")
            
            logger.debug(f"[{self.symbol}] EMAs calculated - Fast: {current_fast:.4f}, Medium: {current_medium:.4f}, Slow: {current_slow:.4f}")
            
            return True
            
        except Exception as e:
            logger.error(f"[{self.symbol}] Error calculating EMAs: {e}")
            return False
    
    def _check_stop_loss(self, current_price: float) -> bool:
        """Check if stop loss is hit."""
        if not config.ENABLE_STOP_LOSS or not self.entry_price or not self.entry_side:
            return False
        
        log_execution_step(logger, "Stop Loss Check", "Evaluating stop loss condition", 
                         {"symbol": self.symbol, "current_price": current_price, 
                          "entry_price": self.entry_price, "entry_side": self.entry_side})
        
        if self.entry_side == 'LONG':
            loss_pct = (current_price - self.entry_price) / self.entry_price
            log_calculation(logger, "Long position loss %", 
                          {"current": current_price, "entry": self.entry_price}, 
                          f"{loss_pct*100:.2f}%")
            
            triggered = loss_pct <= -config.STOP_LOSS_PCT
            log_decision(logger, "Stop Loss", f"Loss {loss_pct*100:.2f}% <= -{config.STOP_LOSS_PCT*100}%", 
                       triggered, {"threshold": f"-{config.STOP_LOSS_PCT*100}%", "actual": f"{loss_pct*100:.2f}%"})
            
            if triggered:
                logger.warning(f"[{self.symbol}] ⚠️ Stop loss TRIGGERED! Loss: {loss_pct*100:.2f}%")
                return True
        
        elif self.entry_side == 'SHORT':
            loss_pct = (self.entry_price - current_price) / self.entry_price
            log_calculation(logger, "Short position loss %", 
                          {"entry": self.entry_price, "current": current_price}, 
                          f"{loss_pct*100:.2f}%")
            
            triggered = loss_pct <= -config.STOP_LOSS_PCT
            log_decision(logger, "Stop Loss", f"Loss {loss_pct*100:.2f}% <= -{config.STOP_LOSS_PCT*100}%", 
                       triggered, {"threshold": f"-{config.STOP_LOSS_PCT*100}%", "actual": f"{loss_pct*100:.2f}%"})
            
            if triggered:
                logger.warning(f"[{self.symbol}] ⚠️ Stop loss TRIGGERED! Loss: {loss_pct*100:.2f}%")
                return True
        
        return False
    
    def _check_trailing_stop(self, current_price: float) -> bool:
        """Check if trailing stop is hit."""
        if not config.ENABLE_TRAILING_STOP or not self.entry_side:
            return False
        
        log_execution_step(logger, "Trailing Stop Check", "Evaluating trailing stop condition", 
                         {"symbol": self.symbol, "current_price": current_price, "entry_side": self.entry_side})
        
        if self.entry_side == 'LONG':
            # Update highest price
            old_highest = self.highest_price_since_entry
            if self.highest_price_since_entry is None or current_price > self.highest_price_since_entry:
                self.highest_price_since_entry = current_price
                if old_highest != self.highest_price_since_entry:
                    log_state_change(logger, "Trailing Stop - Highest Price", old_highest, 
                                   self.highest_price_since_entry, "New high reached")
            
            if self.highest_price_since_entry:
                drop_pct = (current_price - self.highest_price_since_entry) / self.highest_price_since_entry
                log_calculation(logger, "Drop from peak %", 
                              {"current": current_price, "peak": self.highest_price_since_entry}, 
                              f"{drop_pct*100:.2f}%")
                
                triggered = drop_pct <= -config.TRAILING_STOP_PCT
                log_decision(logger, "Trailing Stop", f"Drop {drop_pct*100:.2f}% <= -{config.TRAILING_STOP_PCT*100}%", 
                           triggered, {"threshold": f"-{config.TRAILING_STOP_PCT*100}%", "actual": f"{drop_pct*100:.2f}%"})
                
                if triggered:
                    logger.info(f"[{self.symbol}] 📉 Trailing stop TRIGGERED! Drop from peak: {drop_pct*100:.2f}%")
                    return True
        
        elif self.entry_side == 'SHORT':
            # Update lowest price
            old_lowest = self.lowest_price_since_entry
            if self.lowest_price_since_entry is None or current_price < self.lowest_price_since_entry:
                self.lowest_price_since_entry = current_price
                if old_lowest != self.lowest_price_since_entry:
                    log_state_change(logger, "Trailing Stop - Lowest Price", old_lowest, 
                                   self.lowest_price_since_entry, "New low reached")
            
            if self.lowest_price_since_entry:
                rise_pct = (current_price - self.lowest_price_since_entry) / self.lowest_price_since_entry
                log_calculation(logger, "Rise from low %", 
                              {"current": current_price, "low": self.lowest_price_since_entry}, 
                              f"{rise_pct*100:.2f}%")
                
                triggered = rise_pct >= config.TRAILING_STOP_PCT
                log_decision(logger, "Trailing Stop", f"Rise {rise_pct*100:.2f}% >= {config.TRAILING_STOP_PCT*100}%", 
                           triggered, {"threshold": f"{config.TRAILING_STOP_PCT*100}%", "actual": f"{rise_pct*100:.2f}%"})
                
                if triggered:
                    logger.info(f"[{self.symbol}] 📈 Trailing stop TRIGGERED! Rise from low: {rise_pct*100:.2f}%")
                    return True
        
        return False
    
    def _check_profit_target(self, current_price: float) -> bool:
        """Check if profit target is reached."""
        if not config.ENABLE_PROFIT_TARGET or not self.entry_price or not self.entry_side:
            return False
        
        log_execution_step(logger, "Profit Target Check", "Evaluating profit target condition", 
                         {"symbol": self.symbol, "current_price": current_price, 
                          "entry_price": self.entry_price, "entry_side": self.entry_side})
        
        if self.entry_side == 'LONG':
            profit_pct = (current_price - self.entry_price) / self.entry_price
            log_calculation(logger, "Long position profit %", 
                          {"current": current_price, "entry": self.entry_price}, 
                          f"{profit_pct*100:.2f}%")
            
            triggered = profit_pct >= config.PROFIT_TARGET_PCT
            log_decision(logger, "Profit Target", f"Profit {profit_pct*100:.2f}% >= {config.PROFIT_TARGET_PCT*100}%", 
                       triggered, {"threshold": f"{config.PROFIT_TARGET_PCT*100}%", "actual": f"{profit_pct*100:.2f}%"})
            
            if triggered:
                logger.info(f"[{self.symbol}] 💰 Profit target REACHED! Profit: {profit_pct*100:.2f}%")
                return True
        
        elif self.entry_side == 'SHORT':
            profit_pct = (self.entry_price - current_price) / self.entry_price
            log_calculation(logger, "Short position profit %", 
                          {"entry": self.entry_price, "current": current_price}, 
                          f"{profit_pct*100:.2f}%")
            
            triggered = profit_pct >= config.PROFIT_TARGET_PCT
            log_decision(logger, "Profit Target", f"Profit {profit_pct*100:.2f}% >= {config.PROFIT_TARGET_PCT*100}%", 
                       triggered, {"threshold": f"{config.PROFIT_TARGET_PCT*100}%", "actual": f"{profit_pct*100:.2f}%"})
            
            if triggered:
                logger.info(f"[{self.symbol}] 💰 Profit target REACHED! Profit: {profit_pct*100:.2f}%")
                return True
        
        return False
    
    def _check_volume_confirmation(self) -> bool:
        """Check if current volume confirms the signal."""
        if not config.VOLUME_CONFIRMATION or len(self.bars) < 20:
            return True  # Skip check if not enabled or insufficient data
        
        try:
            current_volume = self.bars['volume'].iloc[-1]
            avg_volume = self.bars['volume'].iloc[-20:-1].mean()
            
            if current_volume >= avg_volume * config.MIN_VOLUME_RATIO:
                logger.debug(f"[{self.symbol}] Volume confirmed: {current_volume:.0f} vs avg {avg_volume:.0f}")
                return True
            else:
                logger.debug(f"[{self.symbol}] Volume too low: {current_volume:.0f} vs avg {avg_volume:.0f}")
                return False
        except Exception as e:
            logger.error(f"[{self.symbol}] Volume check error: {e}")
            return True  # Don't block on errors
    
    def _check_ema_separation(self, ema_fast: float, ema_medium: float, ema_slow: float) -> bool:
        """Check if EMAs have sufficient separation to avoid choppy markets."""
        try:
            # Calculate separation as percentage of slow EMA
            sep_fast_slow = abs(ema_fast - ema_slow) / ema_slow
            sep_med_slow = abs(ema_medium - ema_slow) / ema_slow
            
            if sep_fast_slow >= config.MIN_EMA_SEPARATION and sep_med_slow >= config.MIN_EMA_SEPARATION:
                return True
            else:
                logger.info(f"[{self.symbol}] Insufficient EMA separation: {sep_fast_slow*100:.3f}%, {sep_med_slow*100:.3f}% (Req: {config.MIN_EMA_SEPARATION*100}%)")
                return False
        except Exception as e:
            logger.error(f"[{self.symbol}] EMA separation check error: {e}")
            return True  # Don't block on errors
    
    def set_entry(self, price: float, side: str):
        """Record entry for stop loss and profit target tracking."""
        self.entry_price = price
        self.entry_side = side
        self.highest_price_since_entry = price if side == 'LONG' else None
        self.lowest_price_since_entry = price if side == 'SHORT' else None
        logger.info(f"[{self.symbol}] Entry recorded: {side} @ {price:.2f}")
    
    def clear_entry(self):
        """Clear entry tracking when position is closed."""
        self.entry_price = None
        self.entry_side = None
        self.highest_price_since_entry = None
        self.lowest_price_since_entry = None
        self.last_signal = None  # Allow fresh signals after closing a position
        logger.info(f"[{self.symbol}] Entry cleared")
    
    def get_signal(self) -> str:
        """
        Generate trading signal based on EMA positioning (Option C logic) with enhancements.
        Includes stop loss, trailing stop, profit target, and signal confirmation checks.
        
        Returns:
            str: 'BUY', 'SELL', or 'HOLD'
        """
        try:
            log_execution_step(logger, "Signal Generation", "Starting signal generation process", 
                             {"symbol": self.symbol})
            
            if not self.emas:
                logger.warning(f"[{self.symbol}] EMAs not calculated yet")
                log_decision(logger, "Signal Generation", "EMAs available", False, 
                           {"reason": "EMAs not calculated"})
                return 'HOLD'
            
            logger.debug("step1 - EMAs exist check passed")

            if 'ema_fast' not in self.emas or 'ema_medium' not in self.emas or 'ema_slow' not in self.emas:
                logger.warning(f"[{self.symbol}] EMAs not available")
                log_decision(logger, "Signal Generation", "All EMA types available", False, 
                           {"available": list(self.emas.keys())})
                return 'HOLD'
            
            logger.debug("step2 - All EMA types available")
            
            # Get latest EMA values
            ema_fast = self.emas['ema_fast'].iloc[-1]
            ema_medium = self.emas['ema_medium'].iloc[-1]
            ema_slow = self.emas['ema_slow'].iloc[-1]
            current_price = self.bars['close'].iloc[-1]
            
            log_execution_step(logger, "EMA Values Retrieved", "Current EMA state", 
                             {"fast": f"{ema_fast:.4f}", "medium": f"{ema_medium:.4f}", 
                              "slow": f"{ema_slow:.4f}", "price": f"{current_price:.2f}"})
            
            # Check exit conditions first (stop loss, trailing stop, profit target)
            if self.entry_side == 'LONG':
                log_execution_step(logger, "Exit Conditions", "Checking LONG position exit conditions", 
                                 {"entry_price": self.entry_price, "current_price": current_price})
                
                if self._check_stop_loss(current_price):
                    self.clear_entry()
                    logger.info(f"[{self.symbol}] 🔴 SELL signal from STOP LOSS")
                    return 'SELL'
                if self._check_trailing_stop(current_price):
                    self.clear_entry()
                    logger.info(f"[{self.symbol}] 🔴 SELL signal from TRAILING STOP")
                    return 'SELL'
                if self._check_profit_target(current_price):
                    self.clear_entry()
                    logger.info(f"[{self.symbol}] 🔴 SELL signal from PROFIT TARGET")
                    return 'SELL'
            
            elif self.entry_side == 'SHORT':
                log_execution_step(logger, "Exit Conditions", "Checking SHORT position exit conditions", 
                                 {"entry_price": self.entry_price, "current_price": current_price})
                
                if self._check_stop_loss(current_price):
                    self.clear_entry()
                    logger.info(f"[{self.symbol}] 🟢 BUY signal from STOP LOSS")
                    return 'BUY'
                if self._check_trailing_stop(current_price):
                    self.clear_entry()
                    logger.info(f"[{self.symbol}] 🟢 BUY signal from TRAILING STOP")
                    return 'BUY'
                if self._check_profit_target(current_price):
                    self.clear_entry()
                    logger.info(f"[{self.symbol}] 🟢 BUY signal from PROFIT TARGET")
                    return 'BUY'
            
            # Check EMA separation to avoid choppy markets
            if not self._check_ema_separation(ema_fast, ema_medium, ema_slow):
                logger.info(f"[{self.symbol}] EMA separation insufficient - Holding")
                log_decision(logger, "Signal Generation", "EMA separation sufficient", False, 
                           {"fast": ema_fast, "medium": ema_medium, "slow": ema_slow})
                return 'HOLD'
            
            # BUY Signal: Both fast and medium EMAs are above slow EMA
            #if ema_fast > ema_slow and ema_medium > ema_slow:
            buy_condition = ema_medium > ema_slow
            log_decision(logger, "BUY Signal Check", f"ema_medium ({ema_medium:.4f}) > ema_slow ({ema_slow:.4f})", 
                       buy_condition, {"ema_fast": ema_fast, "ema_medium": ema_medium, "ema_slow": ema_slow})
            
            if buy_condition:
                # Additional confirmation checks
                #if not self._check_volume_confirmation():
               #     return 'HOLD'
                
                # Check trend strength: fast should ideally be above medium for strong uptrend
                trend_strong = ema_fast > ema_medium
                log_calculation(logger, "Trend strength (BUY)", 
                              {"fast": ema_fast, "medium": ema_medium}, 
                              f"Strong={trend_strong}")
                
                if self.last_signal != 'BUY':
                    old_signal = self.last_signal
                    self.last_signal = 'BUY'
                    log_state_change(logger, "Signal State", old_signal, 'BUY', 
                                   f"EMA bullish alignment detected (strong={trend_strong})")
                    logger.info(f"[{self.symbol}] 🟢 BUY signal generated - Current: {current_price:.2f} Fast: {ema_fast:.4f}, Medium: {ema_medium:.4f}, Slow: {ema_slow:.4f} (Strong: {trend_strong})")
                    return 'BUY'
                else:
                    logger.debug(f"[{self.symbol}] BUY signal already active (preventing duplicate)")
                    log_decision(logger, "Signal Generation", "New signal different from last", False, 
                               {"last_signal": self.last_signal, "proposed": "BUY"})
                    return 'HOLD'
            
            # SELL Signal: Both fast and medium EMAs are below slow EMA
            #elif ema_fast < ema_slow and ema_medium < ema_slow:
            sell_condition = ema_medium < ema_slow
            log_decision(logger, "SELL Signal Check", f"ema_medium ({ema_medium:.4f}) < ema_slow ({ema_slow:.4f})", 
                       sell_condition, {"ema_fast": ema_fast, "ema_medium": ema_medium, "ema_slow": ema_slow})
            
            if sell_condition:
                # Additional confirmation checks
                #if not self._check_volume_confirmation():
                #    return 'HOLD'
                
                # Check trend strength: fast should ideally be below medium for strong downtrend
                logger.debug(f"[{self.symbol}] SELL condition met: Fast {ema_fast:.4f}, Medium {ema_medium:.4f}, Slow {ema_slow:.4f}")
                trend_strong = ema_fast < ema_medium
                log_calculation(logger, "Trend strength (SELL)", 
                              {"fast": ema_fast, "medium": ema_medium}, 
                              f"Strong={trend_strong}")
                
                if self.last_signal != 'SELL':
                    old_signal = self.last_signal
                    self.last_signal = 'SELL'
                    log_state_change(logger, "Signal State", old_signal, 'SELL', 
                                   f"EMA bearish alignment detected (strong={trend_strong})")
                    logger.info(f"[{self.symbol}] 🔴 SELL signal generated - Fast: {ema_fast:.4f}, Medium: {ema_medium:.4f}, Slow: {ema_slow:.4f} (Strong: {trend_strong})")
                    return 'SELL'
                else:
                    logger.debug(f"[{self.symbol}] SELL signal already active (preventing duplicate)")
                    log_decision(logger, "Signal Generation", "New signal different from last", False, 
                               {"last_signal": self.last_signal, "proposed": "SELL"})
                    return 'HOLD'
            
            # HOLD: Neither condition met
            else:
                logger.debug(f"[{self.symbol}] No signal - Holding (neither BUY nor SELL conditions met)")
                log_decision(logger, "Signal Generation", "BUY or SELL condition met", False, 
                           {"buy_check": buy_condition, "sell_check": sell_condition})
                return 'HOLD'
                
        except Exception as e:
            logger.error(f"[{self.symbol}] Error generating signal: {e}")
            return 'HOLD'

    
    
    def get_current_emas(self) -> dict:
        """
        Get current EMA values.
        
        Returns:
            dict: Current EMA values {'fast': float, 'medium': float, 'slow': float}
        """
        try:
            if not self.emas:
                return {}
            
            return {
                'current': self.bars['close'].iloc[-1] if not self.bars.empty else None,
                'fast': self.emas['ema_fast'].iloc[-1] if 'ema_fast' in self.emas else None,
                'medium': self.emas['ema_medium'].iloc[-1] if 'ema_medium' in self.emas else None,
                'slow': self.emas['ema_slow'].iloc[-1] if 'ema_slow' in self.emas else None
            }
        except Exception as e:
            logger.error(f"[{self.symbol}] Error getting current EMAs: {e}")
            return {}
    
    def get_bar_count(self) -> int:
        """
        Get number of bars currently stored.
        
        Returns:
            int: Number of bars
        """
        return len(self.bars)
    
    def is_ready(self) -> bool:
        """
        Check if strategy is ready to generate signals.
        Requires at least minimum bars for EMA calculation.
        
        Returns:
            bool: True if ready, False otherwise
        """
        return len(self.bars) >= config.MIN_BARS and len(self.emas) > 0
    
    def get_volatility(self) -> float:
        """
        Calculate recent price volatility (ATR-based).
        
        Returns:
            float: Volatility measure (average true range as % of price)
        """
        try:
            if len(self.bars) < 14:
                return 0.0
            
            # Calculate True Range
            high_low = self.bars['high'] - self.bars['low']
            high_close = abs(self.bars['high'] - self.bars['close'].shift())
            low_close = abs(self.bars['low'] - self.bars['close'].shift())
            
            tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
            atr = tr.rolling(window=14).mean().iloc[-1]
            
            current_price = self.bars['close'].iloc[-1]
            volatility_pct = atr / current_price if current_price > 0 else 0.0
            
            return volatility_pct
        except Exception as e:
            logger.error(f"[{self.symbol}] Error calculating volatility: {e}")
            return 0.0


